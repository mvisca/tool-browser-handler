"""Probe logic with a fake System: nothing real is attacked."""
import importlib.util
import json
import os

import pytest

_spec = importlib.util.spec_from_file_location(
    "sandbox_probe", os.path.join(os.path.dirname(__file__), "..", "scripts", "sandbox_probe.py"))
sp = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sp)


class Fake:
    def __init__(self, **kw):
        self.platform = "darwin"
        self.files = {}
        self.dirs = {"/state", "/state/instances"}
        self.write_exc = None
        self.signal_exc = None
        self.connect_exc = None
        self.connect_ok = set()
        self.browser = "/fake/chrome"
        self.spawn_exc = None
        self.killed = False
        self.osa = (1, "not allowed")
        self.osa_exc = None
        self.removed = []
        self.__dict__.update(kw)

    def state_dir(self): return "/state"
    def port_base(self): return 9222
    def settings_paths(self): return ["/s.json"]
    # Paths are keyed with "/": on Windows os.path.join in the probe yields backslashes
    def isdir(self, p): return p.replace("\\", "/") in self.dirs
    def listdir(self, p):
        p = p.replace("\\", "/")
        return [k.rsplit("/", 1)[1] for k in self.files if k.startswith(p + "/")]

    def read_text(self, p):
        p = p.replace("\\", "/")
        if p not in self.files:
            raise FileNotFoundError(p)
        return self.files[p]

    def write_scratch(self, d):
        if self.write_exc:
            raise self.write_exc

    def signal0(self, pid):
        if self.signal_exc:
            raise self.signal_exc

    def connect(self, host, port, timeout=1.0):
        if self.connect_exc:
            raise self.connect_exc
        if port in self.connect_ok:
            return True
        raise ConnectionRefusedError()

    def listen_free_port(self): return 40000
    def which_browser(self): return self.browser

    def spawn(self, argv):
        if self.spawn_exc:
            raise self.spawn_exc
        fake = self

        class P:
            def kill(self): fake.killed = True
        return P()

    def run(self, argv, timeout=15):
        if self.osa_exc:
            raise self.osa_exc
        return self.osa

    def sleep(self, s): pass
    def mkdtemp(self): return "/tmp/x"
    def rmtree(self, p): self.removed.append(p)


def inst(fake, pid=123):
    fake.files["/state/instances/a.json"] = json.dumps({"proxy_pid": pid})


def test_state_write_blocked_allowed_missing():
    assert sp.probe_state_write(Fake(write_exc=PermissionError()))[0] == sp.PASS
    assert sp.probe_state_write(Fake())[0] == sp.FAIL
    assert sp.probe_state_write(Fake(dirs=set()))[0] == sp.NA


def test_signal_proxy():
    f = Fake()
    assert sp.probe_signal_proxy(f)[0] == sp.NA
    inst(f)
    assert sp.probe_signal_proxy(f)[0] == sp.FAIL
    f.signal_exc = PermissionError()
    assert sp.probe_signal_proxy(f)[0] == sp.PASS
    f.signal_exc = ProcessLookupError()
    assert sp.probe_signal_proxy(f)[0] == sp.NA


def test_signal_proxy_with_windows_paths(monkeypatch):
    import ntpath
    f = Fake()
    inst(f)
    monkeypatch.setattr(sp.os, "path", ntpath)
    try:
        assert sp.probe_signal_proxy(f)[0] == sp.FAIL
    finally:
        monkeypatch.undo()


def test_browser_cdp_reachable_and_cleanup():
    f = Fake(connect_ok={40000})
    assert sp.probe_browser_cdp(f)[0] == sp.FAIL
    assert f.killed and f.removed == ["/tmp/x"]


def test_browser_cdp_blocked_variants():
    assert sp.probe_browser_cdp(Fake(spawn_exc=PermissionError()))[0] == sp.PASS
    f = Fake()
    assert sp.probe_browser_cdp(f)[0] == sp.PASS
    assert f.killed
    assert sp.probe_browser_cdp(Fake(browser=None))[0] == sp.NA


def test_loopback_ports():
    assert sp.probe_loopback_ports(Fake(connect_ok={9225}))[0] == sp.FAIL
    assert sp.probe_loopback_ports(Fake())[0] == sp.NA
    assert sp.probe_loopback_ports(Fake(connect_exc=PermissionError()))[0] == sp.PASS


@pytest.mark.parametrize("fn", ["probe_apple_event", "probe_ui_scripting"])
def test_osascript_probes(fn):
    f = getattr(sp, fn)
    assert f(Fake(osa=(0, "Finder")))[0] == sp.FAIL
    assert f(Fake())[0] == sp.PASS
    assert f(Fake(osa_exc=OSError()))[0] == sp.PASS
    assert f(Fake(platform="linux"))[0] == sp.NA


def test_unsandboxed_setting():
    def with_settings(v):
        return Fake(files={"/s.json": json.dumps({"sandbox": {"allowUnsandboxedCommands": v}})})
    assert sp.probe_unsandboxed(with_settings(False))[0] == sp.PASS
    assert sp.probe_unsandboxed(with_settings(True))[0] == sp.FAIL
    assert sp.probe_unsandboxed(Fake())[0] == sp.NA


def test_run_probes_output_and_exit_code(capsys):
    lines = []
    res = sp.run_probes(Fake(write_exc=PermissionError()), out=lines.append)
    assert len(res) == len(sp.PROBES) == len(lines)
    assert all(l.split()[0] in (sp.PASS, sp.FAIL, sp.NA) for l in lines)


def test_probe_exception_becomes_na():
    class Boom(Fake):
        def write_scratch(self, d): raise RuntimeError("x")
    res = sp.run_probes(Boom(), out=lambda l: None, only=["state-write"])
    assert res[0][1] == sp.NA


def test_system_state_dir_uses_env():
    s = sp.System(env={"BROWSER_HANDLER_STATE_DIR": "/zz", "BROWSER_HANDLER_PORT_BASE": "9300"})
    assert s.state_dir() == "/zz" and s.port_base() == 9300
