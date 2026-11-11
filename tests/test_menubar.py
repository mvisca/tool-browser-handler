"""Lógica pura del icono (title_for, menu_model): se carga el módulo sin PyObjC."""
import importlib.machinery
import importlib.util
import sys

import pytest

from conftest import REPO


@pytest.fixture
def mb(monkeypatch, state_dir):
    # Sin AppKit: los imports de PyObjC fallan y el módulo carga solo la lógica pura
    for m in ("objc", "AppKit", "Foundation"):
        monkeypatch.setitem(sys.modules, m, None)
    path = str(REPO / "bin" / "browser-handler-menubar")
    loader = importlib.machinery.SourceFileLoader("bh_menubar", path)
    spec = importlib.util.spec_from_loader("bh_menubar", loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    assert not hasattr(mod, "Bar")
    return mod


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
    """Primer item cuyo título empieza por prefix: en el menú y, si no, dentro de los submenús."""
    flat, todo = [], list(items)
    while todo:
        i = todo.pop(0)
        if isinstance(i, dict):
            flat.append(i)
            todo += i["sub"] or []
    return next(i for i in flat if i["title"].startswith(prefix))


def more(items):
    return titles(find(items, "More")["sub"])


# --- barra

def test_title_sin_estado(mb):
    assert mb.title_for(None) == ("questionmark.circle", "", True)


def test_title_vacio(mb):
    assert mb.title_for(state()) == ("ladybug", "", True)


def test_title_varias_instancias(mb):
    s = state(instances=[inst("chrome", 9222), inst("chrome.admin", 9223)])
    assert mb.title_for(s) == ("ladybug.fill", " :9222 :9223", False)


def test_title_incluye_otros(mb):
    s = state(others=[{"pid": 5, "addr": "127.0.0.1:9333", "name": "Chrome", "exposed": False}])
    assert mb.title_for(s) == ("ladybug.fill", " :9333", False)


def test_title_pendientes(mb):
    s = state(instances=[inst("chrome", 9222, pending=["Page.navigate"]),
                         inst("brave", 9223, pending=["Input.dispatchKeyEvent", "Runtime.evaluate"])])
    assert mb.title_for(s) == ("ladybug.fill", " :9222 :9223 ⏳3", False)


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


# --- menú

def test_menu_sin_estado(mb):
    items = mb.menu_model(None)
    assert titles(items)[0].startswith("browser-handler: could not read")
    assert items[-1]["action"] == "quit:"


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
    # Iniciar solo ofrece los navegadores cuya instancia por defecto no está en marcha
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
    """Arriba solo las instancias: con el nombre de su sesión (y color) o, sin sesión viva, su nombre.
    Las sesiones sin navegador no se listan; el proyecto se omite si el nombre ya lo contiene; recorte a LABEL_MAX."""
    s = state(instances=[dict(inst("brave.s42", 9226)), inst("brave.s7", 9228), inst("brave.s44", 9227)],
              sessions=[{"id": "y", "pid": 43, "cwd": "/tmp/otro", "name": "web"},
                        {"id": "x", "pid": 42, "cwd": "/tmp/proj", "name": "api", "color": "green"},
                        {"id": "z", "pid": 44, "cwd": "/tmp/tool-browser-handler", "name": "tool-browser-handler-2a-con-un-nombre-largo"}])
    items = mb.menu_model(s)
    t = titles(items)
    assert t[:3] == ["● api · proj · :9226 · 1 tab", "brave.s7 · :9228 · 1 tab",
                     "tool-browser-handler-2a-con… · :9227 · 1 tab"]
    assert items[0]["color"] == "green" and items[0]["sub"][-1]["title"] == "Stop"
    assert not any("web" in x for x in t)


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
    assert t[0] == "Browser-handler · proj · :9226 · 1 tab"
