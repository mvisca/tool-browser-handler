import asyncio
import gc
import importlib.machinery
import importlib.util
import os
import signal
import subprocess
import sys
import types

import pytest

from conftest import REPO, TESTS, WIN

PROXY = REPO / "bin" / "browser-handler-proxy"


def load_proxy():
    loader = importlib.machinery.SourceFileLoader("bh_proxy_under_test", str(PROXY))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


async def test_tareas_de_fondo_sobreviven_al_recolector_de_basura(state_dir, tmp_path):
    # Regression: the pipe reader and the browser watcher were created with create_task without
    # keeping the reference. asyncio only references them weakly: the GC destroyed them mid-wait
    # (GeneratorExit), the reader ended, the proxy exited and closed Chrome a few seconds after
    # the MCP connected (right when most objects are created).
    mod = load_proxy()
    args = mod.parse_args(["--instance", "gc", "--port", "0", "--browser-bin", str(TESTS / "fake_browser.py"),
                           "--profile-dir", str(tmp_path / "profile")])
    proxy = mod.Proxy(args)
    await proxy.launch()
    try:
        await asyncio.sleep(0.1)
        gc.collect()
        gc.collect()
        await asyncio.sleep(0.2)
        assert not proxy.stop.is_set()
        assert proxy.proc.returncode is None
    finally:
        await proxy.terminate_browser()


def make(mod, tmp_path, *extra):
    args = mod.parse_args(["--instance", "t", "--port", "0", "--browser-bin", str(TESTS / "fake_browser.py"),
                           "--profile-dir", str(tmp_path / "profile"), "--", *extra])
    return mod.Proxy(args)


# --- Browser command line ---

def test_browser_py_fake_goes_through_the_interpreter_only_on_win32():
    mod = load_proxy()
    for plat, first in (("win32", [sys.executable, "/t/fake.py"]), ("linux", ["/t/fake.py"])):
        cmd = mod.browser_cmd("/t/fake.py", "/p", [], ["--remote-debugging-pipe"], plat)
        assert cmd[:len(first)] == first and cmd[len(first)] == "--remote-debugging-pipe"
    assert mod.browser_cmd("C:\\b\\brave.exe", "/p", [], [], "win32")[0] == "C:\\b\\brave.exe"


@pytest.mark.parametrize("platform", ["darwin", "linux", "win32"])
def test_comando_nunca_abre_puerto_cdp(platform):
    mod = load_proxy()
    cmd = mod.browser_cmd("/b/chrome", "/p", ["--x", "--remote-debugging-port=9222", "--remote-debugging-port",
                                              "--remote-debugging-address=0.0.0.0"],
                          ["--remote-debugging-pipe"], platform)
    assert cmd[:2] == ["/b/chrome", "--remote-debugging-pipe"] and "--x" in cmd and "--user-data-dir=/p" in cmd
    assert not [a for a in cmd if a.startswith(mod.PORT_FLAGS)]
    assert ("--use-mock-keychain" in cmd) == (platform == "darwin")
    # Linux: no KDE Wallet / GNOME Keyring prompt for the isolated profile
    assert ("--password-store=basic" in cmd) == (platform == "linux")


@pytest.mark.parametrize("path", ["/var/lib/flatpak/exports/bin/com.google.Chrome",
                                  "/home/u/.local/share/flatpak/exports/bin/org.chromium.Chromium"])
def test_flatpak_reenvia_fds_3_y_4(path):
    mod = load_proxy()
    cmd = mod.browser_cmd(path, "/p", [], ["--remote-debugging-pipe"], "linux")
    app = path.rsplit("/", 1)[1]
    assert cmd[:5] == ["flatpak", "run", "--forward-fd=3", "--forward-fd=4", app]
    assert cmd[5] == "--remote-debugging-pipe"
    # Outside Linux or not an export: the binary as is
    assert mod.browser_cmd("/usr/bin/chromium", "/p", [], [], "linux")[0] == "/usr/bin/chromium"


@pytest.mark.skipif(WIN, reason="remap_fds runs in the child of preexec_fn, which only exists on POSIX")
def test_remap_fds_no_pisa_fuentes_que_ya_ocupan_3_o_4(tmp_path):
    # In a fresh process the first pipe takes 3 and 4: mapping crosses them ({3: 4, 4: 3} style) and
    # the targets must end up connected to the right ends.
    code = f"""
import importlib.machinery, importlib.util, os, sys
loader = importlib.machinery.SourceFileLoader("p", {str(PROXY)!r})
spec = importlib.util.spec_from_loader("p", loader); mod = importlib.util.module_from_spec(spec); loader.exec_module(mod)
for fd in (3, 4):
    try: os.close(fd)
    except OSError: pass
a_r, a_w = os.pipe()
b_r, b_w = os.pipe()
assert {{a_r, a_w}} == {{3, 4}}, (a_r, a_w)
mod.remap_fds({{3: a_w, 4: a_r}})
os.write(3, b"x")
assert os.read(4, 1) == b"x"
assert os.get_inheritable(3) and os.get_inheritable(4)
print("ok")
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=30,
                         cwd=str(REPO / "lib"))
    assert out.stdout.strip() == "ok", out.stderr


# --- Windows (mocked: msvcrt, handles, STARTUPINFO) ---

def fake_windows():
    calls = []
    msvcrt = types.SimpleNamespace(get_osfhandle=lambda fd: 1000 + fd)
    os_mod = types.SimpleNamespace(set_handle_inheritable=lambda h, v: calls.append((h, v)))

    class STARTUPINFO:
        lpAttributeList = None

    sp = types.SimpleNamespace(STARTUPINFO=STARTUPINFO, CREATE_NEW_PROCESS_GROUP=0x200)
    return msvcrt, os_mod, sp, calls


def test_windows_pasa_handles_heredables_en_io_pipes():
    mod = load_proxy()
    msvcrt, os_mod, sp, calls = fake_windows()
    flags, kw = mod.windows_spawn(7, 9, msvcrt=msvcrt, os_mod=os_mod, subprocess_mod=sp)
    assert flags == ["--remote-debugging-pipe", "--remote-debugging-io-pipes=1007,1009"]
    assert calls == [(1007, True), (1009, True)]
    assert kw["close_fds"] is True and kw["creationflags"] == 0x200
    assert kw["startupinfo"].lpAttributeList == {"handle_list": [1007, 1009]}
    assert "preexec_fn" not in kw and "pass_fds" not in kw


async def test_windows_launch_lanza_con_handles_y_sin_puerto(tmp_path, state_dir, monkeypatch):
    mod = load_proxy()
    msvcrt, os_mod, sp, _ = fake_windows()
    real = mod.windows_spawn
    monkeypatch.setattr(mod, "windows_spawn", lambda r, w: real(r, w, msvcrt=msvcrt, os_mod=os_mod, subprocess_mod=sp))
    seen = {}

    async def fake_exec(*cmd, **kw):
        seen["cmd"], seen["kw"] = cmd, kw
        raise RuntimeError("stop")

    monkeypatch.setattr(mod.asyncio, "create_subprocess_exec", fake_exec)
    proxy = make(mod, tmp_path, "--remote-debugging-port=9222")
    proxy.platform = "win32"
    before = len(os.listdir("/dev/fd")) if os.path.isdir("/dev/fd") else None
    with pytest.raises(RuntimeError):
        await proxy.launch()
    cmd = seen["cmd"]
    assert cmd[0] == sys.executable and cmd[1].endswith("fake_browser.py")   # a .py fake goes via the interpreter
    assert cmd[2] == "--remote-debugging-pipe" and cmd[3].startswith("--remote-debugging-io-pipes=")
    assert not [a for a in cmd if a.startswith(mod.PORT_FLAGS)] and "--use-mock-keychain" not in cmd
    assert seen["kw"]["close_fds"] is True and "preexec_fn" not in seen["kw"]
    if before is not None:  # the four pipe ends were closed
        assert len(os.listdir("/dev/fd")) == before


async def test_windows_io_por_hilos_con_navegador_falso(tmp_path, state_dir, monkeypatch):
    # The thread-based pipe I/O used on Windows, exercised end to end with the fake browser. On Windows it
    # is the real handle pipe (--remote-debugging-io-pipes); elsewhere the same I/O over POSIX fds.
    mod = load_proxy()
    if not WIN:
        monkeypatch.setattr(mod, "windows_spawn", lambda r, w: (
            ["--remote-debugging-pipe"],
            {"close_fds": False, "preexec_fn": lambda: mod.remap_fds({3: r, 4: w}), "start_new_session": True}))
    proxy = make(mod, tmp_path)
    proxy.platform = "win32"
    await proxy.launch()
    try:
        assert isinstance(proxy.wtransport, mod.ThreadPipe)
        v = await proxy.internal("Browser.getVersion")
        assert v["product"] == "FakeChrome/1.0"
        big = "x" * 300_000  # larger than a pipe buffer: write is not lost or reordered
        r = await proxy.internal("Test.echo", {"big": big})
        assert r["params"]["big"] == big
        proxy.pipe_send({"id": 999, "method": "Test.exit"})
        await asyncio.wait_for(proxy.stop.wait(), 10)
    finally:
        await proxy.terminate_browser()
        for t in proxy.bg_tasks:
            t.cancel()


def test_windows_senales_ctrl_break_y_ctrl_c(tmp_path, monkeypatch):
    mod = load_proxy()
    proxy = make(mod, tmp_path)
    proxy.platform = "win32"
    installed = {}
    monkeypatch.setattr(mod.signal, "signal", lambda s, h: installed.__setitem__(s, h))
    monkeypatch.setattr(mod.signal, "SIGBREAK", 21, raising=False)

    class Loop:
        def call_soon_threadsafe(self, fn):
            fn()

        def add_signal_handler(self, *a):
            raise NotImplementedError

    proxy.install_signals(Loop())
    assert set(installed) == {signal.SIGINT, 21}
    installed[21](21, None)
    assert proxy.signaled and proxy.stop.is_set()


def test_navegador_falso_lee_handles_de_windows():
    sys.path.insert(0, str(TESTS))
    import fake_browser
    opened = []
    msvcrt = types.SimpleNamespace(open_osfhandle=lambda h, flags: opened.append((h, flags)) or h + 1)
    assert fake_browser.pipe_fds(["--x", "--remote-debugging-io-pipes=11,22"], msvcrt=msvcrt) == (12, 23)
    assert [h for h, _ in opened] == [11, 22]
    assert opened[0][1] & os.O_WRONLY == 0 and opened[1][1] & os.O_WRONLY
    assert fake_browser.pipe_fds(["--remote-debugging-pipe"]) == (3, 4)
