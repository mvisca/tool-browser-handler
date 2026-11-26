"""Session tab "Apply <color> to Claude Code": visibility, per-proxy token on the POST, automatic request at launch.
restart-session is a fake (BROWSER_HANDLER_RESTART_CMD): no real process is ever signaled."""
import asyncio
import json
import os
import re
import sys

import aiohttp
import pytest

from conftest import write_fake
from test_proxy import Proxy, wait_for
from test_proxy_color import owner, session, set_color

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="restart-session is not supported on Windows")

APPLY = "/_browser-handler/owner/apply"
FAKE = """import os, sys
with open(os.environ["FAKE_RESTART_LOG"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
print("browser-handler: the Claude Code session will restart with color x after the current turn")
"""


def setup(state_dir, tmp_path, color=None, wrapped=True):
    me, env = session(tmp_path, color=color)
    if wrapped:
        (state_dir / "sessions").mkdir(exist_ok=True)
        (state_dir / "sessions" / ("0" * 36)).write_text(f"{me} claude /tmp/proj\nwrapped {os.getppid()}\n")
    log = tmp_path / "restart.log"
    env.update({"BROWSER_HANDLER_RESTART_CMD": str(write_fake(tmp_path, "fake-bh", FAKE)),
                "FAKE_RESTART_LOG": str(log)})
    p = Proxy(state_dir, tmp_path, instance=f"chrome.s{me}", env=env, profile=tmp_path / "profile")
    return me, p, log


def calls(log):
    return log.read_text().splitlines() if log.exists() else []


def token_of(page):
    return re.search(r'data-t="([^"]+)"', page).group(1)


async def post(p, token=None, origin=None):
    headers = {}
    if token is not None:
        headers["X-Browser-Handler-Token"] = token
    if origin is not None:
        headers["Origin"] = origin
    async with aiohttp.ClientSession() as s:
        async with s.post(p.base + APPLY, headers=headers) as r:
            return r.status, await r.text()


async def test_sin_color_y_reiniciable_pide_reinicio_una_vez_y_boton_con_token(state_dir, tmp_path):
    me, p, log = setup(state_dir, tmp_path)
    try:
        p.wait_ready()
        page, j = await owner(p)
        frame = j["frame_color"]
        want = f"restart-session --pid {me} --color {frame} --when-idle"
        assert wait_for(lambda: calls(log) == [want])
        assert j["restartable"] is True
        assert f"Apply {frame} to Claude Code" in page
        assert re.search(r'<button id="apply"[^>]*style=""', page)
        # no token, wrong token, foreign origin: rejected without running anything
        assert (await post(p))[0] == 403
        assert (await post(p, token="nope"))[0] == 403
        assert (await post(p, token=token_of(page), origin="http://localhost:3000"))[0] == 403
        assert calls(log) == [want]
        status, text = await post(p, token=token_of(page), origin=p.base)
        assert status == 200
        body = json.loads(text)
        assert body["ok"] is True and "after the current turn" in body["message"]
        assert calls(log) == [want, want]
        await asyncio.sleep(0.6)  # a few owner polls: the automatic request is not repeated
        assert calls(log) == [want, want]
    finally:
        p.stop()


async def test_no_reiniciable_sin_boton_ni_peticion(state_dir, tmp_path):
    me, p, log = setup(state_dir, tmp_path, wrapped=False)
    try:
        p.wait_ready()
        page, j = await owner(p)
        assert j["restartable"] is False
        assert re.search(r'<button id="apply"[^>]*style="display:none"', page)
        assert "Copy /color" in page
        status, text = await post(p, token=token_of(page))
        assert status == 409 and json.loads(text)["ok"] is False
        await asyncio.sleep(0.6)
        assert calls(log) == []
    finally:
        p.stop()


async def test_con_color_sincronizado_sin_boton_ni_peticion_y_boton_si_cambia(state_dir, tmp_path):
    me, p, log = setup(state_dir, tmp_path, color="blue")
    try:
        p.wait_ready()
        page, j = await owner(p)
        assert (j["synced"], j["restartable"]) == (True, True)
        assert re.search(r'<button id="apply"[^>]*style="display:none"', page)
        status, _ = await post(p, token=token_of(page))
        assert status == 409  # already synced: nothing to apply
        set_color(tmp_path, "red")
        await asyncio.sleep(0.6)
        page, j = await owner(p)
        assert j["synced"] is False
        assert "Apply blue to Claude Code" in page and re.search(r'<button id="apply"[^>]*style=""', page)
        assert calls(log) == []  # the session has a real color: never automatic
    finally:
        p.stop()
