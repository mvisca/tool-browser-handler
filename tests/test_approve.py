import os
import subprocess

from conftest import REPO

APPROVE = REPO / "bin" / "browser-handler-approve"


def run(*args, **env):
    e = dict(os.environ)
    e.pop("BROWSER_HANDLER_APPROVE_TIMEOUT", None)
    e.pop("BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER", None)
    e["BROWSER_HANDLER_APPROVE_DRYRUN"] = "1"
    e.update(env)
    return subprocess.run([str(APPROVE), *args], capture_output=True, text=True, env=e, timeout=10)


def test_dryrun_default_answer_n():
    r = run("chrome", "Page.navigate", '{"url":"https://x"}')
    assert r.returncode == 0
    assert r.stdout == "N\n"
    assert "display dialog" in r.stderr


def test_dryrun_answer_from_env():
    for a in ("Y", "A", "N"):
        r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER=a)
        assert r.stdout == a + "\n"


def test_dryrun_invalid_answer_is_n():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_DRYRUN_ANSWER="X")
    assert r.stdout == "N\n"


def test_escapes_quotes_and_backslashes():
    r = run("chrome", 'Runtime.evaluate"x', r'{"expression":"a\\b"}')
    assert r.returncode == 0
    assert r'Runtime.evaluate\"x' in r.stderr
    # El JSON se muestra como "clave: valor"; la barra invertida del valor queda escapada.
    assert r'expression: a\\b' in r.stderr


def test_readable_text_and_risk():
    s = run("chrome", "Page.navigate", '{"url":"https://example.com"}').stderr
    assert "Abrir la dirección https://example.com" in s
    assert "Riesgo: medio" in s
    assert "Comando técnico: Page.navigate" in s
    assert "Riesgo: alto" in run("chrome", "Runtime.evaluate", '{"expression":"1"}').stderr


def test_empty_params_and_truncated_json():
    assert "Detalles: sin parámetros" in run("chrome", "Audits.enable", "{}").stderr
    s = run("chrome", "Page.navigate", '{"url":"https://exa').stderr
    assert 'Detalles: {\\"url\\":\\"https://exa' in s


def test_buttons_default_n_and_title():
    r = run("chrome.admin", "Input.dispatchMouseEvent", "{}")
    s = r.stderr
    assert '{"N — denegar", "Y — esta vez", "A — siempre"}' in s
    assert "default button 1" in s
    assert 'with title "browser-handler"' in s
    assert "with icon caution" in s
    assert "navegador «chrome.admin»" in s


def test_no_args_prints_n():
    r = run()
    assert r.returncode == 0
    assert r.stdout == "N\n"


def test_no_args_without_dryrun_prints_n():
    r = run(BROWSER_HANDLER_APPROVE_DRYRUN="0")
    assert r.returncode == 0
    assert r.stdout == "N\n"


def test_giving_up_default():
    r = run("chrome", "Page.navigate", "{}")
    assert "giving up after 115" in r.stderr


def test_giving_up_respects_timeout():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_TIMEOUT="30")
    assert "giving up after 25" in r.stderr


def test_giving_up_minimum_5():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_TIMEOUT="3")
    assert "giving up after 5" in r.stderr


def test_giving_up_invalid_timeout_uses_default():
    r = run("chrome", "Page.navigate", "{}", BROWSER_HANDLER_APPROVE_TIMEOUT="abc")
    assert "giving up after 115" in r.stderr
