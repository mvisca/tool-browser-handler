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
