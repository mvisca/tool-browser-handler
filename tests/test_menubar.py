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
    return next(i for i in items if isinstance(i, dict) and i["title"].startswith(prefix))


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
    assert mb.title_for(s) == ("pause.circle.fill", " PAUSA", False)


def test_title_pausa_sin_instancias(mb):
    assert mb.title_for(state(paused=True))[:2] == ("pause.circle.fill", " PAUSA")


def test_title_expuesto_gana(mb):
    s = state(exposed=True, paused=True, instances=[inst("chrome", 9222, pending=["Page.navigate"])])
    assert mb.title_for(s) == ("exclamationmark.triangle.fill", " EXPUESTO", False)


def test_pending_count(mb):
    s = state(instances=[inst("chrome", 9222, pending=["A.b", "C.d"]), inst("brave", 9223)])
    assert mb.pending_count(s) == 2
    assert mb.pending_count(state()) == 0


# --- menú

def test_menu_sin_estado(mb):
    items = mb.menu_model(None)
    assert titles(items)[0].startswith("browser-handler: no se pudo leer")
    assert items[-1]["action"] == "quit:"


def test_menu_vacio(mb):
    items = mb.menu_model(state())
    t = titles(items)
    assert "browser-handler parado (puerto 9222)" in t
    assert not any(x.startswith(("Sin sesiones", "Perfiles guardados")) for x in t)
    start = find(items, "Iniciar")
    assert [(x["title"], x["action"], x["arg"]) for x in start["sub"]] == [
        ("Chrome  (por defecto)", "start:", "chrome"), ("Brave", "start:", "brave")]
    assert find(items, "Pausar al modelo")["action"] == "pause:"
    assert find(items, "Ver acciones")["action"] == "actions:"
    assert items[-1] == {"title": "Salir del icono", "action": "quit:", "arg": None, "enabled": True, "sub": None,
                         "color": None}


def test_menu_instancias_con_detener(mb):
    s = state(instances=[inst("chrome", 9222, tabs=3), inst("chrome.admin", 9223, tabs=2, pending=["Page.navigate"])])
    items = mb.menu_model(s)
    a = find(items, "chrome.admin")
    assert a["title"] == "chrome.admin · :9223 · 2 pestañas · 1 pendiente"
    assert a["enabled"] and [(x["title"], x["action"], x["arg"]) for x in a["sub"]] == [
        ("Detener", "stop:", "chrome.admin")]
    assert find(items, "chrome · ")["title"] == "chrome · :9222 · 3 pestañas"
    # Iniciar solo ofrece los navegadores cuya instancia por defecto no está en marcha
    assert [x["arg"] for x in find(items, "Iniciar")["sub"]] == ["brave"]


def test_menu_plurales(mb):
    items = mb.menu_model(state(instances=[inst("brave", 9222, tabs=1, pending=["A.b", "C.d"])]))
    assert find(items, "brave · ")["title"] == "brave · :9222 · 1 pestaña · 2 pendientes"


def test_menu_pausa(mb):
    items = mb.menu_model(state(paused=True, instances=[inst("chrome", 9222)]))
    r = find(items, "Reanudar al modelo")
    assert r["action"] == "resume:" and r["enabled"]
    assert not any(isinstance(i, dict) and i["title"].startswith("Pausar") for i in items)
    assert "PAUSA: el modelo no puede actuar" in titles(items)


def test_menu_pendientes_listados(mb):
    items = mb.menu_model(state(instances=[inst("chrome", 9222, pending=["Page.navigate"])]))
    assert "   esperando aprobación: Page.navigate" in titles(items)


def test_menu_expuesto(mb):
    s = state(exposed=True, others=[{"pid": 7, "addr": "0.0.0.0:9229", "name": "Brave Browser", "exposed": True}])
    t = titles(mb.menu_model(s))
    assert "   ⚠ EXPUESTO · Brave Browser · pid 7 · 0.0.0.0:9229" in t


def test_menu_ocupado(mb):
    items = mb.menu_model(state(instances=[inst("chrome", 9222)]), busy=True)
    assert "Trabajando…" in titles(items)
    assert not any(isinstance(i, dict) and i["title"].startswith(("Iniciar", "Pausar", "Limpiar")) for i in items)
    assert find(items, "chrome · ")["sub"] is None


def test_menu_sesiones_y_perfiles(mb):
    s = state(instances=[inst("chrome", 9222)],
              sessions=[{"id": "x", "pid": 42, "cwd": "/tmp/proj"}],
              profiles=[{"name": "chrome", "kb": 2048}, {"name": "chrome.admin", "kb": 1024}])
    items = mb.menu_model(s)
    t = titles(items)
    assert "proj · sin navegador" in t
    assert "Perfiles guardados: 2 · 3 MB" in t
    clean = find(items, "Limpiar perfiles")
    assert [(x["title"], x["arg"]) for x in clean["sub"]] == [
        ("Confirmar: borrar todos (cierra el navegador)", None),
        ("Solo chrome", "chrome"), ("Solo chrome.admin", "chrome.admin")]


def test_menu_pestanas_de_la_instancia(mb):
    i = dict(inst("brave.s42", 9226), pages=[{"id": "P1", "title": "Inicio", "url": "http://localhost:3000/"},
                                             {"id": "P2", "title": "", "url": "http://localhost:3000/" + "x" * 80}])
    sub = find(mb.menu_model(state(instances=[i])), "brave.s42")["sub"]
    assert [(x["title"], x["action"], x["arg"]) for x in sub[:1]] == [("Inicio", "focus:", (9226, "P1", 200))]
    assert sub[1]["title"].endswith("…") and len(sub[1]["title"]) == 60
    assert sub[2] == mb.SEP and sub[3]["title"] == "Detener"


def test_menu_una_linea_por_sesion(mb):
    """Cada sesión sale una vez: con navegador (puerto, pestañas, submenú) o atenuada «sin navegador»;
    sus perfiles no se repiten abajo; las instancias y perfiles sin sesión viva sí."""
    i = dict(inst("brave.s42", 9226), color="green")
    s = state(instances=[i, inst("brave.s7", 9228)],
              sessions=[{"id": "y", "pid": 43, "cwd": "/tmp/otro", "name": "web"},
                        {"id": "x", "pid": 42, "cwd": "/tmp/proj", "name": "api", "color": "green"}],
              profiles=[{"name": "brave.s42", "kb": 2048}, {"name": "brave.s7", "kb": 1024},
                        {"name": "chrome.admin", "kb": 1024}])
    items = mb.menu_model(s)
    t = titles(items)
    assert t[:3] == ["● api · proj · :9226 · 1 pestaña", "web · otro · sin navegador", "brave.s7 · :9228 · 1 pestaña"]
    assert items[0]["color"] == "green" and items[0]["sub"][-1]["title"] == "Detener"
    assert items[1]["sub"] is None and not items[1]["enabled"]
    assert "Perfiles guardados: 2 · 2 MB" in t and "   brave.s42 · 2 MB" not in t


def test_menu_ver_acciones_y_log(mb, state_dir):
    t = {i["title"]: i for i in mb.menu_model(state()) if isinstance(i, dict)}
    assert not t["Ver acciones"]["enabled"] and not t["Ver log"]["enabled"]
    (state_dir / "actions.jsonl").write_text("{}\n")
    (state_dir / "chrome.browser.log").write_text("x\n")
    t = {i["title"]: i for i in mb.menu_model(state()) if isinstance(i, dict)}
    assert t["Ver acciones"]["enabled"] and t["Ver log"]["enabled"]
    assert mb.actions_file() == state_dir / "actions.jsonl"
    assert mb.latest_log() == state_dir / "chrome.browser.log"


def test_menu_elegir_navegador_por_defecto(mb):
    items = mb.menu_model(state(default="", recommended="brave", habitual="chrome"))
    sub = find(items, "Navegador por defecto: sin elegir")["sub"]
    assert [(x["title"], x["action"], x["arg"]) for x in sub] == [
        ("Chrome  (tu navegador habitual)", "use:", "chrome"), ("Brave  (recomendado)", "use:", "brave")]
    sub = find(mb.menu_model(state(default="brave", recommended="brave")), "Navegador por defecto")["sub"]
    assert sub[1]["title"] == "Brave  ✓  (recomendado)"


def test_menu_sin_navegadores(mb):
    t = titles(mb.menu_model(state(installed=[], default="")))
    assert "Ningún navegador soportado instalado" in t


def test_menu_nombre_de_sesion(mb):
    i = dict(inst("chrome.s42", 9226), session="Browser-handler")
    s = state(instances=[i], sessions=[{"id": "x", "pid": 42, "agent": "claude", "cwd": "/tmp/proj",
                                        "name": "Browser-handler"}])
    t = titles(mb.menu_model(s))
    assert t[0] == "Browser-handler · proj · :9226 · 1 pestaña"
