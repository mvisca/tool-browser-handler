import asyncio
import gc
import importlib.machinery
import importlib.util

from conftest import REPO, TESTS

PROXY = REPO / "bin" / "browser-handler-proxy"


def load_proxy():
    loader = importlib.machinery.SourceFileLoader("bh_proxy_under_test", str(PROXY))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


async def test_tareas_de_fondo_sobreviven_al_recolector_de_basura(state_dir, tmp_path):
    # Regresión: el lector del pipe y el vigilante del navegador se creaban con create_task sin
    # guardar la referencia. asyncio solo los referencia débilmente: el GC los destruía en plena
    # espera (GeneratorExit), el lector terminaba, el proxy salía y cerraba Chrome a los pocos
    # segundos de conectarse el MCP (justo cuando más objetos se crean).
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
