"""Pure model of the icon (browser_handler.menu) and what both frontends make of it: loaded without PyObjC or pystray."""
import importlib
import sys

import pytest


@pytest.fixture
def mb(state_dir):
    from browser_handler import menu
    return menu


@pytest.fixture
def appkit(monkeypatch):
    # No AppKit: PyObjC imports fail and the frontend loads only its pure part
    for m in ("objc", "AppKit", "Foundation"):
        monkeypatch.setitem(sys.modules, m, None)
    monkeypatch.delitem(sys.modules, "browser_handler.tray_appkit", raising=False)
    mod = importlib.import_module("browser_handler.tray_appkit")
    assert not hasattr(mod, "Bar")
    yield mod
    sys.modules.pop("browser_handler.tray_appkit", None)


@pytest.fixture
def pyst(monkeypatch):
    monkeypatch.setitem(sys.modules, "pystray", None)   # the pure part never imports pystray
    from browser_handler import tray_pystray
    return tray_pystray


def inst(name, port, tabs=1, pending=()):
    browser, _, profile = name.partition(".")
    return {"name": name, "browser": browser, "profile": profile or "default", "port": port,
            "pid": 100 + port - 9222, "browser_pid": 200, "tabs": tabs,
            "pending": [{"method": m, "since": 1.0} for m in pending]}


def state(**kw):
    s = {"port": 9222, "default": "chrome", "exposed": False, "paused": False,
         "installed": ["chrome", "brave"], "instances": [], "own": None, "others": [],
         "sessions": [], "profiles": []}
    s.update(kw)
    return s


def titles(items):
    return [i["title"] if isinstance(i, dict) else i for i in items]


def find(items, prefix):
    """First item whose title starts with prefix: in the menu and, failing that, inside submenus."""
    flat, todo = [], list(items)
    while todo:
        i = todo.pop(0)
        if isinstance(i, dict):
            flat.append(i)
            todo += i["sub"] or []
    return next(i for i in flat if i["title"].startswith(prefix))


def more(items):
    return titles(find(items, "More")["sub"])


# --- bar

def test_title_sin_estado(mb):
    assert mb.title_for(None) == ("questionmark.circle", "", True)


def test_title_vacio(mb):
    assert mb.title_for(state()) == ("ladybug", "", True)


def test_title_varias_instancias(mb):
    s = state(instances=[inst("chrome", 9222), inst("chrome.admin", 9223)])
    assert mb.title_for(s) == ("ladybug.fill", "", False)


def test_title_incluye_otros(mb):
    s = state(others=[{"pid": 5, "addr": "127.0.0.1:9333", "name": "Chrome", "exposed": False}])
    assert mb.title_for(s) == ("ladybug.fill", "", False)


def test_title_pendientes(mb):
    s = state(instances=[inst("chrome", 9222, pending=["Page.navigate"]),
                         inst("brave", 9223, pending=["Input.dispatchKeyEvent", "Runtime.evaluate"])])
    assert mb.title_for(s) == ("ladybug.fill", " ⏳3", False)


def test_title_pausa(mb):
    s = state(paused=True, instances=[inst("chrome", 9222)])
    assert mb.title_for(s) == ("pause.circle.fill", " PAUSED", False)


def test_title_pausa_sin_instancias(mb):
    assert mb.title_for(state(paused=True))[:2] == ("pause.circle.fill", " PAUSED")


def test_title_expuesto_gana(mb):
    s = state(exposed=True, paused=True, instances=[inst("chrome", 9222, pending=["Page.navigate"])])
    assert mb.title_for(s) == ("exclamationmark.triangle.fill", " EXPOSED", False)


def test_pending_count(mb):
    s = state(instances=[inst("chrome", 9222, pending=["A.b", "C.d"]), inst("brave", 9223)])
    assert mb.pending_count(s) == 2
    assert mb.pending_count(state()) == 0


# --- menu

def test_menu_sin_estado(mb):
    items = mb.menu_model(None)
    assert titles(items)[0].startswith("browser-handler: could not read")
    assert items[-1]["action"] == "quit:"


def test_menu_reparar_solo_si_hace_falta(mb):
    assert titles(mb.menu_model(None))[:2] == ["browser-handler: could not read the state", "Repair"]
    assert find(mb.menu_model(None), "Repair")["action"] == "repair:"
    assert "Repair" not in titles(mb.menu_model(state()))
    assert "Repair" not in titles(mb.menu_model(state(problems=[])))
    items = mb.menu_model(state(problems=["icon autostart missing"]))
    assert titles(items)[:2] == ["Repair", "-"] and items[0]["action"] == "repair:"
    assert "Repair" not in titles(mb.menu_model(state(problems=["x"]), busy=True))
    assert mb.cli_args("repair:", None) == ["doctor", "--fix"]


def test_resumen_de_reparacion(mb):
    out = "FIXED closed orphan\nSKIP x: reason\nOK    icon running\n"
    assert mb.summary(out, 0) == "Repaired: FIXED closed orphan; SKIP x: reason"
    assert mb.summary("FAIL icon stopped\n", 1) == "Repair incomplete: FAIL icon stopped"
    assert mb.summary("", 1) == "Repair incomplete (exit 1)"


def test_menu_vacio(mb):
    items = mb.menu_model(state())
    t = titles(items)
    assert t == ["No browser open", "-", "Pause the model", "More"]
    start = find(items, "Start")
    assert [(x["title"], x["action"], x["arg"]) for x in start["sub"]] == [
        ("Chrome  (default)", "start:", "chrome"), ("Brave", "start:", "brave")]
    assert find(items, "Pause the model")["action"] == "pause:"
    assert find(items, "View actions")["action"] == "actions:"
    assert more(items) == ["Start", "Default browser", "View actions", "View log", "-", "Exit"]
    assert find(items, "Exit")["action"] == "quit:"


def test_menu_instancias_con_detener(mb):
    s = state(instances=[inst("chrome", 9222, tabs=3), inst("chrome.admin", 9223, tabs=2, pending=["Page.navigate"])])
    items = mb.menu_model(s)
    a = find(items, "chrome.admin")
    assert a["title"] == "chrome.admin · :9223 · 2 tabs · 1 pending"
    assert a["enabled"] and [(x["title"], x["action"], x["arg"]) for x in a["sub"]] == [
        ("Stop", "stop:", "chrome.admin")]
    assert find(items, "chrome · ")["title"] == "chrome · :9222 · 3 tabs"
    # Start only offers browsers whose default instance isn't running
    assert [x["arg"] for x in find(items, "Start")["sub"]] == ["brave"]


def test_menu_plurales(mb):
    items = mb.menu_model(state(instances=[inst("brave", 9222, tabs=1, pending=["A.b", "C.d"])]))
    assert find(items, "brave · ")["title"] == "brave · :9222 · 1 tab · 2 pending"


def test_menu_pausa(mb):
    items = mb.menu_model(state(paused=True, instances=[inst("chrome", 9222)]))
    r = find(items, "Resume the model")
    assert r["action"] == "resume:" and r["enabled"]
    assert not any(isinstance(i, dict) and i["title"].startswith("Pause") for i in items)
    assert "PAUSED: the model cannot act" in titles(items)


def test_menu_pendientes_listados(mb):
    items = mb.menu_model(state(instances=[inst("chrome", 9222, pending=["Page.navigate"])]))
    assert "   waiting for approval: Page.navigate" in titles(items)


def test_menu_expuesto(mb):
    s = state(exposed=True, others=[{"pid": 7, "addr": "0.0.0.0:9229", "name": "Brave Browser", "exposed": True}])
    t = titles(mb.menu_model(s))
    assert "   ⚠ EXPOSED · Brave Browser · pid 7 · 0.0.0.0:9229" in t


def test_menu_ocupado(mb):
    items = mb.menu_model(state(instances=[inst("chrome", 9222)]), busy=True)
    assert "Working…" in titles(items)
    assert not any(isinstance(i, dict) and i["title"].startswith(("Pause", "More")) for i in items)
    assert find(items, "chrome · ")["sub"] is None


def test_menu_limpiar_perfiles_en_more(mb):
    s = state(instances=[inst("chrome", 9222)], profiles=[{"name": "chrome", "kb": 2048}, {"name": "chrome.admin", "kb": 1024}])
    items = mb.menu_model(s)
    assert not any(t.startswith(("Saved profiles", "   chrome")) for t in titles(items))
    clean = find(items, "Clean profiles (3 MB)")
    assert [(x["title"], x["arg"]) if x != mb.SEP else x for x in clean["sub"]] == [
        ("Confirm: delete all (closes the browser)", None), "-",
        ("Only chrome · 2 MB", "chrome"), ("Only chrome.admin · 1 MB", "chrome.admin")]


def test_menu_pestanas_de_la_instancia(mb):
    i = dict(inst("brave.s42", 9226), pages=[{"id": "P1", "title": "Inicio", "url": "http://localhost:3000/"},
                                             {"id": "P2", "title": "", "url": "http://localhost:3000/" + "x" * 80}])
    sub = find(mb.menu_model(state(instances=[i])), "brave.s42")["sub"]
    assert [(x["title"], x["action"], x["arg"]) for x in sub[:1]] == [("Inicio", "focus:", (9226, "P1", 200))]
    assert sub[1]["title"].endswith("…") and len(sub[1]["title"]) == mb.TAB_MAX
    assert sub[2] == mb.SEP and sub[3]["title"] == "Stop"


def test_menu_solo_sesiones_con_navegador(mb):
    """Only instances at the top: with their session name (and color) or, with no live session, their name.
    Sessions without a browser aren't listed; no project folder next to the name; truncated to LABEL_MAX."""
    s = state(instances=[dict(inst("brave.s42", 9226)), inst("brave.s7", 9228), inst("brave.s44", 9227)],
              sessions=[{"id": "y", "pid": 43, "cwd": "/tmp/otro", "name": "web"},
                        {"id": "x", "pid": 42, "cwd": "/tmp/proj", "name": "api", "color": "green"},
                        {"id": "z", "pid": 44, "cwd": "/tmp/tool-browser-handler", "name": "tool-browser-handler-2a-con-un-nombre-largo"}])
    items = mb.menu_model(s)
    t = titles(items)
    assert t[:3] == ["● api · :9226 · 1 tab", "brave.s7 · :9228 · 1 tab",
                     "tool-browser-handler-2a-con… · :9227 · 1 tab"]
    assert items[0]["color"] == "green" and items[0]["sub"][-1]["title"] == "Stop"
    assert not any("web" in x for x in t)


def test_menu_dot_only_real_session_color(mb):
    """The frame color is not a fallback: a session without /color has no dot even if its frame is colored."""
    s = state(instances=[dict(inst("brave.s42", 9226), color="", frame_color="orange")],
              sessions=[{"id": "x", "pid": 42, "cwd": "/tmp/proj", "name": "api", "color": ""}])
    items = mb.menu_model(s)
    assert titles(items)[0] == "api · :9226 · 1 tab" and not items[0]["color"]


def test_menu_ver_acciones_y_log(mb, state_dir):
    items = mb.menu_model(state())
    assert not find(items, "View actions")["enabled"] and not find(items, "View log")["enabled"]
    (state_dir / "actions.jsonl").write_text("{}\n")
    (state_dir / "chrome.browser.log").write_text("x\n")
    items = mb.menu_model(state())
    assert find(items, "View actions")["enabled"] and find(items, "View log")["enabled"]
    assert mb.actions_file() == state_dir / "actions.jsonl"
    assert mb.latest_log() == state_dir / "chrome.browser.log"


def test_menu_elegir_navegador_por_defecto(mb):
    items = mb.menu_model(state(default="", recommended="brave", habitual="chrome"))
    sub = find(items, "Default browser: not chosen")["sub"]
    assert [(x["title"], x["action"], x["arg"]) for x in sub] == [
        ("Chrome  (your usual browser)", "use:", "chrome"), ("Brave  (recommended)", "use:", "brave")]
    sub = find(mb.menu_model(state(default="brave", recommended="brave")), "Default browser")["sub"]
    assert sub[1]["title"] == "Brave  ✓  (recommended)"


def test_menu_sin_navegadores(mb):
    assert "No supported browser installed" in more(mb.menu_model(state(installed=[], default="")))


def test_menu_nombre_de_sesion(mb):
    i = dict(inst("chrome.s42", 9226), session="Browser-handler")
    s = state(instances=[i], sessions=[{"id": "x", "pid": 42, "agent": "claude", "cwd": "/tmp/proj",
                                        "name": "Browser-handler"}])
    t = titles(mb.menu_model(s))
    assert t[0] == "Browser-handler · :9226 · 1 tab"


# --- frontends

SAMPLE = dict(paused=False, instances=[dict(inst("brave.s42", 9226, pending=["Page.navigate"]),
                                            pages=[{"id": "P1", "title": "Inicio", "url": "http://x/"}]),
                                       inst("chrome", 9222)],
              sessions=[{"id": "x", "pid": 42, "cwd": "/tmp/proj", "name": "api", "color": "green"}],
              profiles=[{"name": "chrome", "kb": 2048}],
              others=[{"pid": 7, "addr": "0.0.0.0:9229", "name": "Brave Browser", "exposed": True}])


def strip_titles(nodes):
    return [n if n == "-" else n[1:4] + (strip_titles(n[4]) if n[4] else None, n[5]) for n in nodes]


def all_titles(nodes):
    out = []
    for n in nodes:
        if n != "-":
            out.append(n[0])
            out += all_titles(n[4] or [])
    return out


@pytest.mark.parametrize("busy", [False, True])
@pytest.mark.parametrize("s", [None, {}, SAMPLE, dict(SAMPLE, paused=True)])
def test_frontends_mismo_modelo(mb, appkit, pyst, s, busy):
    """Both frontends render the same model: same tree, actions, args and enabled; only the dot differs."""
    model = mb.menu_model(None if s is None else state(**s), busy)
    a, p = appkit.render(model), pyst.render(model, emoji=True)
    assert strip_titles(a) == strip_titles(p)
    assert [t.replace("🟢", "●") for t in all_titles(p)] == all_titles(a)
    assert appkit.menu_model is pyst.menu_model is mb.menu_model


def test_pystray_punto_de_color(mb, appkit, pyst):
    model = mb.menu_model(state(**SAMPLE))
    assert pyst.render(model, emoji=True)[0][0] == "🟢 api · :9226 · 1 tab · 1 pending"
    assert appkit.render(model)[0][0] == "● api · :9226 · 1 tab · 1 pending"
    assert pyst.label(mb.item("● x", color="magenta"), emoji=True) == "● x"
    assert {pyst.label(mb.item("● x", color=c), emoji=True)[0]
            for c in ("red", "orange", "yellow", "green", "blue", "purple")} == set("🔴🟠🟡🟢🔵🟣")


def test_pystray_sin_fuente_emoji_sin_punto(mb, pyst):
    """Without a color emoji font GTK draws a box: no dot at all (not a plain ●, menus cannot color it)."""
    model = mb.menu_model(state(**SAMPLE))
    assert pyst.render(model, emoji=False)[0][0] == "api · :9226 · 1 tab · 1 pending"
    assert pyst.label(mb.item("● x", color="magenta"), emoji=False) == "x"
    assert pyst.label(mb.item("● x"), emoji=False) == "● x"   # no color: title untouched


def test_pystray_detecta_fuente_emoji(pyst):
    def run(out):
        return lambda cmd, **kw: type("R", (), {"stdout": out, "cmd": cmd})()

    assert pyst.has_color_emoji("linux", run("Noto Color Emoji\n"))
    assert not pyst.has_color_emoji("linux", run(""))

    def boom(cmd, **kw):
        raise FileNotFoundError(cmd[0])

    assert not pyst.has_color_emoji("linux", boom)          # no fontconfig: no dots
    assert pyst.has_color_emoji("win32", boom)              # Segoe UI Emoji
    assert pyst.has_color_emoji("darwin", boom)


def test_pystray_tooltip(pyst):
    assert pyst.tooltip(None) == "browser-handler · state unreadable"
    assert pyst.tooltip(state()) == "browser-handler · no browser open"
    assert pyst.tooltip(state(instances=[inst("chrome", 9222)])) == "browser-handler · 1 browser open"
    t = pyst.tooltip(state(paused=True, instances=[inst("chrome", 9222, pending=["Page.navigate"])]))
    assert t == "browser-handler · PAUSED · 1 browser open · 1 awaiting approval"
    assert pyst.tooltip(state(exposed=True)).startswith("browser-handler · EXPOSED")


def test_pystray_icono_por_estado(pyst):
    one, two = [inst("chrome", 9222)], [inst("chrome", 9222), inst("brave", 9223)]
    assert pyst.icon_params(None) == (pyst.GREY, "?", pyst.GREY)
    assert pyst.icon_params(state()) == (pyst.GREY, None, None)                  # idle: gray bug, no badge
    assert pyst.icon_params(state(instances=one)) == (pyst.RED, 1, pyst.BLUE)    # open: red bug + count
    assert pyst.icon_params(state(instances=two))[1] == 2
    assert pyst.icon_params(state(paused=True)) == (pyst.GREY, "pause", pyst.ORANGE)
    assert pyst.icon_params(state(paused=True, instances=one)) == (pyst.RED, "pause", pyst.ORANGE)
    assert pyst.icon_params(state(exposed=True, paused=True)) == (pyst.RED, "warning", pyst.YELLOW)


def test_pystray_icono_se_dibuja(pyst):
    pytest.importorskip("PIL", reason="Pillow is only a dependency on Linux and Windows")
    imgs = {}
    for name, s in (("idle", state()), ("open", state(instances=[inst("chrome", 9222)])),
                    ("many", state(instances=[inst(f"chrome.p{i}", 9225 + i) for i in range(12)])),
                    ("paused", state(paused=True)), ("exposed", state(exposed=True)), ("unknown", None)):
        img = pyst.icon_image(s)
        assert img.size == (64, 64) and img.mode == "RGBA"
        assert img.getbbox() is not None
        imgs[name] = img.tobytes()
    assert len(set(imgs.values())) == len(imgs)   # every state looks different


def test_pystray_sin_bandeja(pyst):
    env = {"DISPLAY": ":1"}
    assert "graphical session" in pyst.tray_missing({}, "appindicator", True)
    assert "no tray backend" in pyst.tray_missing(env, None, None)
    assert "bare X backend" in pyst.tray_missing(env, "xorg", True)
    assert "no system tray" in pyst.tray_missing({"WAYLAND_DISPLAY": "wayland-0"}, "appindicator", False)
    assert pyst.tray_missing(env, "gtk", True) is None
    assert pyst.tray_missing(env, "appindicator", None) is None
    # what is missing, never how to install it
    for why in (pyst.tray_missing({}, None, None), pyst.tray_missing(env, None, None),
                pyst.tray_missing(env, "xorg", None), pyst.tray_missing(env, "gtk", False)):
        assert not any(w in why for w in ("apt", "dnf", "pip", "install"))


def test_pystray_traer_ventana(pyst):
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return type("R", (), {"stdout": "0x01 0 999 host Other\n0x02 0 200 host Brave\n"})()

    pyst.raise_window(200, "linux", which=lambda c: c == "xdotool", run=run)
    assert calls == [["xdotool", "search", "--onlyvisible", "--pid", "200", "windowactivate"]]
    calls.clear()
    pyst.raise_window(200, "linux", which=lambda c: c == "wmctrl", run=run)
    assert calls == [["wmctrl", "-lp"], ["wmctrl", "-ia", "0x02"]]
    calls.clear()
    pyst.raise_window(None, "linux", which=lambda c: True, run=run)
    pyst.raise_window(200, "linux", which=lambda c: False, run=run)
    assert calls == []


def test_tray_elige_frontend():
    from browser_handler import tray
    assert tray.frontend("darwin", {}) == "appkit"
    assert tray.frontend("darwin", {"BROWSER_HANDLER_TRAY": "pystray"}) == "pystray"
    assert tray.frontend("linux", {}) == "pystray"
    assert tray.frontend("win32", {}) == "pystray"


def test_cli_args(mb):
    assert mb.cli_args("start:", "brave") == ["start", "brave"]
    assert mb.cli_args("stop:", "chrome.s42") == ["stop", "chrome.s42"]
    assert mb.cli_args("use:", "chrome") == ["use", "chrome"]
    assert mb.cli_args("pause:", None) == ["pause"] and mb.cli_args("resume:", None) == ["resume"]
    assert mb.cli_args("clean:", None) == ["clean"] and mb.cli_args("clean:", "chrome") == ["clean", "chrome"]
    assert mb.cli_args("focus:", (1, "P", 2)) is None and mb.cli_args("quit:", None) is None


def test_poller_tolera_fallos(mb):
    p, s = mb.Poller(), state()
    assert p.update(s) and not p.update(dict(s))
    assert not p.update(None) and not p.update(None) and p.state == s
    assert p.update(None) and p.state is None          # FAILS_MAX-th failure shows "?"
    assert mb.Poller().update(None) is False            # no state yet: nothing to change


def test_cli_del_repo(mb, monkeypatch):
    if sys.platform == "win32":   # a .py is not executable there: without an installed entry point, python -m
        monkeypatch.setattr(mb.shutil, "which", lambda c: None)
        assert mb.cli_cmd() == [sys.executable, "-m", "browser_handler.cli"]
        monkeypatch.setattr(mb.shutil, "which", lambda c: r"C:\venv\Scripts\browser-handler.exe")
        assert mb.cli_cmd() == [r"C:\venv\Scripts\browser-handler.exe"]
    else:
        assert mb.cli_cmd() == [str(mb.REPO / "bin" / "browser-handler")]


def test_pystray_prueba_backends(pyst):
    """AppIndicator missing makes pystray fail with ValueError: on Linux gtk and then xorg are tried."""
    seen = []

    def importer(fail_until):
        def imp():
            seen.append(env.get("PYSTRAY_BACKEND"))
            if env.get("PYSTRAY_BACKEND") != fail_until:
                raise ValueError("Namespace AppIndicator3 not available")
            return "pystray"
        return imp

    env = {}
    assert pyst.load_pystray(True, env, importer("gtk")) == "pystray" and seen == [None, "gtk"]
    seen.clear()
    env = {}
    assert pyst.load_pystray(True, env, importer("nope")) is None and seen == [None, "gtk", "xorg"]
    seen.clear()
    env = {"PYSTRAY_BACKEND": "appindicator"}   # chosen by the user: not overridden
    assert pyst.load_pystray(True, env, importer("gtk")) is None and seen == ["appindicator"]
    seen.clear()
    env = {}
    assert pyst.load_pystray(False, env, importer("gtk")) is None and seen == [None]


def test_cli_outcome_resume_and_whitelist(mb):
    assert mb.cli_outcome(["resume"], 0) == "Resumed"
    assert mb.cli_outcome(["resume"], 1, "", "Challenge not passed\nmore") == "Resume not done: Challenge not passed"
    assert mb.cli_outcome(["resume"], 2, "out message", "") == "Resume not done: out message"
    assert mb.cli_outcome(["resume"], 3) == "Resume not done: exit 3"
    assert mb.cli_outcome(["whitelist", "add", "x"], 1, "", "denied") == "Whitelist change not done: denied"
    assert mb.cli_outcome(["whitelist", "add", "x"], 0) == "Whitelist updated"


def test_cli_outcome_keeps_repair_and_is_silent_otherwise(mb):
    assert mb.cli_outcome(mb.REPAIR_ARGS, 0, "FIXED a") == mb.summary("FIXED a", 0)
    assert mb.cli_outcome(["pause"], 1, "", "boom") is None and mb.cli_outcome(["stop", "x"], 0) is None


def test_frontends_notify_resume_outcome(mb, appkit, pyst, monkeypatch):
    import types
    from unittest import mock
    cases = [(0, "", "Resumed"), (1, "Challenge not passed\n", "Resume not done: Challenge not passed")]
    for rc, err, want in cases:
        run = mock.Mock(return_value=types.SimpleNamespace(returncode=rc, stdout="", stderr=err))
        monkeypatch.setattr("subprocess.run", run)
        seen = []
        t = types.SimpleNamespace(busy=False, icon=mock.Mock(), tick=lambda: None, notify=seen.append)
        monkeypatch.setattr("threading.Thread", lambda target, daemon: types.SimpleNamespace(start=target))
        pyst.Tray.run_cli(t, ["resume"])
        assert seen == [want]


# --- alert watcher wiring

def test_watcher_logs_and_notifies_each_alert(mb, state_dir):
    got = {"log": [], "notify": []}
    w = mb.Watcher(state_dir, notify=lambda t, m: got["notify"].append(m),
                   log=lambda k, d: got["log"].append(k), spawn=lambda f: f())
    first = {"instances": [{"name": "chrome"}], "paused": False, "others": []}
    w.check(first)
    w.check({"instances": [], "paused": False, "others": []})
    assert got["log"] == ["proxy-died"] and len(got["notify"]) == 1 and "chrome" in got["notify"][0]


def test_watcher_is_silent_after_a_cli_stop(mb, state_dir):
    from browser_handler import watch
    got = []
    w = mb.Watcher(state_dir, notify=lambda t, m: got.append(m), log=lambda k, d: got.append(k), spawn=lambda f: f())
    w.check({"instances": [{"name": "chrome"}], "paused": False, "others": []})
    watch.mark_stop(state_dir, "chrome")
    w.check({"instances": [], "paused": False, "others": []})
    assert got == []


def test_watcher_ignores_unreadable_status(mb, state_dir):
    got = []
    w = mb.Watcher(state_dir, notify=lambda t, m: got.append(m), log=lambda k, d: got.append(k), spawn=lambda f: f())
    w.check({"instances": [{"name": "chrome"}], "paused": False, "others": []})
    w.check(None)
    w.check({"instances": [{"name": "chrome"}], "paused": False, "others": []})
    assert got == []


def test_watcher_never_raises(mb, state_dir):
    def boom(*a):
        raise OSError("x")
    w = mb.Watcher(state_dir, notify=boom, log=boom, spawn=lambda f: f())
    w.check({"instances": [{"name": "chrome"}], "paused": False, "others": []})
    w.check({"instances": [], "paused": False, "others": []})


def test_frontends_call_the_watcher_each_poll(appkit, pyst):
    import inspect
    assert "watcher" in inspect.getsource(pyst.Tray.tick)
    assert "watcher" in inspect.getsource(appkit).split("def tick_")[1].split("def ")[0]


def test_session_row_falls_back_to_folder_without_name(mb):
    s = state(instances=[inst("brave.s42", 9226)], sessions=[{"id": "x", "pid": 42, "cwd": "/tmp/proj", "name": ""}])
    assert titles(mb.menu_model(s))[0] == "proj · :9226 · 1 tab"
