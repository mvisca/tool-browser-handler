"""bootstrap: stable runtime in the data dir. Venv creation, pip and the finish step are injected fakes."""
import os
import subprocess
import time

import pytest

from conftest import REPO, cli_argv, isolated_env, write_fake

from browser_handler.cli import bootstrap as bs
from browser_handler.osl import paths

READY = "browser-handler: ready"


class Rig:
    def __init__(self, tmp_path, platform="darwin", pyver=(3, 11), npx=True, browsers=("chrome",)):
        self.data, self.state = tmp_path / "data", tmp_path / "state"
        self.root = tmp_path / "plugin"
        (self.root / "bin").mkdir(parents=True)
        (self.root / "pyproject.toml").write_text('[project]\nname = "x"\nversion = "1.2.3"\n')
        (self.root / "requirements.txt").write_text("aiohttp\n")
        self.env = {"BROWSER_HANDLER_DATA_DIR": str(self.data), "BROWSER_HANDLER_STATE_DIR": str(self.state),
                    "BROWSER_HANDLER_INSTALLED": " ".join(browsers)}
        self.platform, self.pyver, self.npx = platform, pyver, npx
        self.runs, self.spawned, self.finished = [], [], []
        self.now = time.time()

    @property
    def runtime(self):
        return self.data / "runtime"

    def deps(self):
        def run(argv, log):
            self.runs.append(argv)
            if "venv" in argv:  # python -m venv <dir>
                py = self.runtime / "venv" / "bin" / "python"
                py.parent.mkdir(parents=True, exist_ok=True)
                py.write_text("")
            return 0
        return bs.Deps(env=self.env, platform=self.platform, home=str(self.data), root=str(self.root), run=run,
                       spawn=lambda argv, log: self.spawned.append(argv),
                       which=lambda c: "/bin/npx" if self.npx else None, pyver=self.pyver, now=lambda: self.now)

    def go(self, *args, **kw):
        out = []
        rc = bs.bootstrap(list(args), self.deps(), out=out.append)
        return rc, out

    def job(self):
        return bs.bootstrap(["--job"], self.deps(), out=lambda s: None)

    def fresh(self):
        """Mark the runtime as fully installed for this root."""
        py = self.runtime / "venv" / "bin" / "python"
        py.parent.mkdir(parents=True)
        py.write_text("")
        (self.runtime / "current").write_text(str(self.root))
        (self.runtime / "version").write_text(bs.compute_version(str(self.root)))


def test_runtime_dir_is_under_data_dir():
    assert paths.runtime_dir({"BROWSER_HANDLER_DATA_DIR": "/d"}, "linux", "/h") == "/d/runtime"
    assert paths.runtime_dir({}, "darwin", "/h") == "/h/.local/share/browser-handler/runtime"
    assert paths.runtime_dir({"LOCALAPPDATA": "C:\\L"}, "win32", "C:\\h") == "C:\\L\\browser-handler\\data\\runtime"


def test_version_is_pyproject_plus_requirements_hash(tmp_path):
    r = Rig(tmp_path)
    v1 = bs.compute_version(str(r.root))
    assert v1.startswith("1.2.3+")
    (r.root / "requirements.txt").write_text("aiohttp\npsutil\n")
    assert bs.compute_version(str(r.root)) != v1


def test_first_run_spawns_background_job_and_prints_one_line(tmp_path):
    r = Rig(tmp_path)
    rc, out = r.go()
    assert rc == 0 and len(out) == 1
    assert out[0].startswith("browser-handler: installing dependencies in the background")
    assert "/mcp" in out[0]
    assert (r.runtime / "current").read_text() == str(r.root)
    assert not (r.runtime / "version").exists()
    assert len(r.spawned) == 1 and r.spawned[0][-2:] == ["bootstrap", "--job"]
    assert r.runs == []  # nothing heavy inline


def test_job_creates_venv_installs_finishes_and_stamps_version(tmp_path):
    r = Rig(tmp_path)
    r.go()
    assert r.job() == 0
    venv_py = str(r.runtime / "venv" / "bin" / "python")
    assert r.runs[0][1:4] == ["-m", "venv", str(r.runtime / "venv")] and "--system-site-packages" not in r.runs[0]
    assert r.runs[1] == [venv_py, "-m", "pip", "install", "-q", "-r", str(r.root / "requirements.txt")]
    assert r.runs[2][0] == venv_py and r.runs[2][-2:] == ["bootstrap", "--finish"]
    assert (r.runtime / "version").read_text() == bs.compute_version(str(r.root))
    assert not (r.runtime / "bootstrap.lock").exists()


def test_job_on_linux_uses_system_site_packages(tmp_path):
    r = Rig(tmp_path, platform="linux")
    r.go()
    r.job()
    assert "--system-site-packages" in r.runs[0]


def test_second_run_is_a_noop_and_fast(tmp_path):
    r = Rig(tmp_path)
    r.fresh()
    t = time.perf_counter()
    rc, out = r.go()
    assert time.perf_counter() - t < 1
    assert (rc, out) == (0, [READY])
    assert r.runs == []
    # only the detached icon check, with the runtime venv's python
    assert r.spawned == [[str(r.runtime / "venv" / "bin" / "python"), str(r.root / "bin" / "browser-handler"),
                          "bootstrap", "--icon"]]


def test_fast_path_still_ready_when_the_icon_job_cannot_start(tmp_path):
    r = Rig(tmp_path)
    r.fresh()
    d = r.deps()

    def boom(argv, log):
        raise OSError("no")
    d.spawn = boom
    out = []
    assert bs.bootstrap([], d, out=out.append) == 0 and out == [READY]


def test_fast_path_skips_prerequisite_checks(tmp_path):
    r = Rig(tmp_path, npx=False, browsers=())
    r.fresh()
    assert r.go() == (0, [READY])


def test_version_change_refreshes_pointer_and_reinstalls(tmp_path):
    r = Rig(tmp_path)
    r.fresh()
    (r.root / "pyproject.toml").write_text('[project]\nversion = "2.0.0"\n')
    rc, out = r.go()
    assert out[0].startswith("browser-handler: installing dependencies") and len(r.spawned) == 1
    assert (r.runtime / "current").read_text() == str(r.root)


def test_moved_plugin_root_repoints_and_relaunches_without_reinstall_message(tmp_path):
    r = Rig(tmp_path)
    r.fresh()
    (r.runtime / "current").write_text("/old/plugin/cache/1.2.3")
    rc, out = r.go()
    assert out == [READY]
    assert (r.runtime / "current").read_text() == str(r.root)
    assert len(r.spawned) == 1 and r.spawned[0][-1] == "--job"  # the job relaunches the tray and refreshes links; venv and pip are skipped
    r.job()
    assert [a for a in r.runs if "venv" in a or "pip" in a] == []
    assert r.runs[-1][-2:] == ["bootstrap", "--finish"]


@pytest.mark.parametrize("kw,needle", [
    (dict(pyver=(3, 9)), "Python ≥ 3.10"),
    (dict(npx=False), "Node.js with npx"),
    (dict(browsers=()), "Chromium-based browser (Chrome, Brave or Chromium)"),
])
def test_missing_prerequisite_gives_one_line_and_installs_nothing(tmp_path, kw, needle):
    r = Rig(tmp_path, **kw)
    rc, out = r.go()
    assert rc == 0 and len(out) == 1 and needle in out[0] and out[0].startswith("browser-handler: ")
    assert "install " not in out[0].replace("installing", "") and "brew" not in out[0] and "apt" not in out[0]
    assert r.spawned == [] and r.runs == []


def test_several_missing_prerequisites_stay_one_line(tmp_path):
    r = Rig(tmp_path, npx=False, browsers=())
    rc, out = r.go()
    assert len(out) == 1 and "Node.js with npx" in out[0] and "Chromium-based browser" in out[0]


def test_lock_held_by_another_session_does_not_spawn_twice(tmp_path):
    r = Rig(tmp_path)
    r.go()
    rc, out = r.go()
    assert out[0].startswith("browser-handler: installing dependencies") and len(r.spawned) == 1


def test_stale_lock_is_removed(tmp_path):
    r = Rig(tmp_path)
    r.go()
    r.now += 11 * 60
    r.go()
    assert len(r.spawned) == 2


def test_failed_job_releases_lock_and_does_not_stamp_version(tmp_path):
    r = Rig(tmp_path)
    r.go()
    d = r.deps()
    d.run = lambda argv, log: 1
    assert bs.bootstrap(["--job"], d, out=lambda s: None) == 1
    assert not (r.runtime / "bootstrap.lock").exists() and not (r.runtime / "version").exists()


def test_bad_args_exit_2(tmp_path):
    r = Rig(tmp_path)
    assert r.go("--nope")[0] == 2


def test_bootstrap_module_imports_only_stdlib_and_light_modules():
    r = subprocess.run([os.sys.executable, "-I", "-c",
                        "import sys; sys.path.insert(0, %r); import browser_handler.cli.bootstrap; "
                        "bad = [m for m in ('psutil', 'aiohttp', 'pystray') if m in sys.modules]; "
                        "sys.exit(len(bad))" % str(REPO / "lib")], capture_output=True)
    assert r.returncode == 0


# --- launcher: venv lookup order (repo .venv, then <data>/runtime/venv)

def _launcher_copy(tmp_path):
    root = tmp_path / "root"
    (root / "bin").mkdir(parents=True)
    (root / "bin" / "browser-handler").write_text((REPO / "bin" / "browser-handler").read_text())
    (root / "bin" / "browser-handler").chmod(0o755)
    os.symlink(REPO / "lib", root / "lib")
    return root


def _fake_venv(venv, mark):
    py = venv / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
    py.parent.mkdir(parents=True)
    write_fake(py.parent, "python", f"import sys\nprint({mark!r})\n")
    return py


@pytest.mark.skipif(os.name == "nt", reason="the fake venv python is a POSIX executable script")
def test_launcher_prefers_repo_venv_then_runtime_venv(tmp_path):
    root = _launcher_copy(tmp_path)
    data = tmp_path / "data"
    env = isolated_env({"BROWSER_HANDLER_DATA_DIR": str(data), "PATH": os.environ.get("PATH", "")})
    _fake_venv(data / "runtime" / "venv", "RUNTIME")
    cli = root / "bin" / "browser-handler"
    r = subprocess.run([os.sys.executable, str(cli), "x"], env=env, capture_output=True, text=True, timeout=30)
    assert r.stdout.strip() == "RUNTIME"
    _fake_venv(root / ".venv", "REPO")
    r = subprocess.run([os.sys.executable, str(cli), "x"], env=env, capture_output=True, text=True, timeout=30)
    assert r.stdout.strip() == "REPO"


# --- icon job (fast path): autostart for this plugin root and the icon running, never a second one

def _icon_rig(tmp_path, platform, procs=None, run_rc=0, env=None):
    import test_install as ti
    r = Rig(tmp_path, platform=platform)
    r.fresh()
    r.env.update({"BROWSER_HANDLER_LAUNCH_AGENTS": str(tmp_path / "la"),
                  "BROWSER_HANDLER_AUTOSTART_DIR": str(tmp_path / "xdg")}, **(env or {}))
    r.calls, r.tray = [], []
    r.reg = ti.FakeWinreg()
    r.procs = dict(procs or {})

    def host():
        from browser_handler.cli.setup import Host
        return Host(platform=platform, home=str(tmp_path / "home"), env=r.env, repo=str(r.root),
                    run=lambda argv: r.calls.append(argv) or run_rc, winreg=r.reg,
                    source=ti.FakeSource(r.procs), spawn=r.tray.append, kill=lambda pid: None,
                    sleep=lambda s: None)
    r.icon = lambda: bs.bootstrap(["--icon"], _with_host(r.deps(), host), out=lambda s: None)
    return r


def _with_host(d, factory):
    d.host = factory
    return d


def test_icon_job_macos_installs_the_launch_agent_with_the_runtime_python(tmp_path):
    r = _icon_rig(tmp_path, "darwin")
    assert r.icon() == 0
    plist = (tmp_path / "la" / "io.github.mvisca.browser-handler-menubar.plist").read_text()
    assert str(r.runtime / "venv" / "bin" / "python") in plist
    assert str(r.root / "bin" / "browser-handler-menubar") in plist
    assert ".venv" not in plist
    assert not (r.runtime / "icon.lock").exists()


def test_icon_job_linux_starts_a_stopped_icon_once(tmp_path):
    r = _icon_rig(tmp_path, "linux", env={"DISPLAY": ":0"})
    r.icon()
    assert len(r.tray) == 1 and (tmp_path / "xdg" / "browser-handler-tray.desktop").exists()
    r.procs[77] = r.tray[0]
    r.icon()
    assert len(r.tray) == 1  # already running: nothing


def test_icon_job_windows_registers_the_run_value(tmp_path):
    r = _icon_rig(tmp_path, "win32")
    r.icon()
    assert any(k[-1] == "browser-handler-tray" for k in r.reg.values)


def test_icon_job_skips_while_another_holds_the_lock(tmp_path):
    r = _icon_rig(tmp_path, "linux", env={"DISPLAY": ":0"})
    (r.runtime / "icon.lock").mkdir()
    assert r.icon() == 0 and r.tray == []
    r.now += 120  # stale lock
    r.icon()
    assert len(r.tray) == 1
