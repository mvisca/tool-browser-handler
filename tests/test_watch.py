"""Alert watcher: pure snapshot diff, cheap sampling of the state dir and the signatures the CLI/gate leave."""
import os
import time

import pytest

from conftest import REPO
from browser_handler import watch
from browser_handler.gate import Whitelist

SEED = REPO / "share" / "whitelist.seed"


def snap(**kw):
    s = {"instances": frozenset(), "stopped": frozenset(), "others": frozenset(), "paused": False,
         "resume": None, "whitelist": None}
    s.update(kw)
    return s


def kinds(alerts):
    return [k for k, _ in alerts]


# --- diff (pure)

def test_first_snapshot_has_no_alerts():
    assert watch.diff(None, snap(instances=frozenset({"chrome"}))) == []


def test_unchanged_state_has_no_alerts():
    s = snap(instances=frozenset({"chrome"}), others=frozenset({(5, "127.0.0.1:9333")}), paused=True)
    assert watch.diff(s, s) == []


def test_proxy_gone_without_stop_alerts():
    a = watch.diff(snap(instances=frozenset({"chrome", "brave"})), snap(instances=frozenset({"brave"})))
    assert kinds(a) == ["proxy-died"] and "chrome" in a[0][1]


def test_proxy_gone_after_stop_does_not_alert():
    prev = snap(instances=frozenset({"chrome"}))
    assert watch.diff(prev, snap(stopped=frozenset({"chrome"}))) == []


def test_foreign_port_alerts_only_when_new():
    prev = snap(others=frozenset({(5, "127.0.0.1:9333")}))
    cur = snap(others=frozenset({(5, "127.0.0.1:9333"), (6, "127.0.0.1:9444")}))
    a = watch.diff(prev, cur)
    assert kinds(a) == ["foreign-port"] and "9444" in a[0][1]


def test_whitelist_mismatch_alerts_once_per_content():
    assert kinds(watch.diff(snap(), snap(whitelist="abc"))) == ["whitelist-changed"]
    assert watch.diff(snap(whitelist="abc"), snap(whitelist="abc")) == []
    assert kinds(watch.diff(snap(whitelist="abc"), snap(whitelist="def"))) == ["whitelist-changed"]
    assert watch.diff(snap(whitelist="abc"), snap(whitelist=None)) == []


def test_whitelist_mismatch_alerts_on_first_snapshot():
    assert kinds(watch.diff(None, snap(whitelist="abc"))) == ["whitelist-changed"]


def test_pause_removed_without_marker_alerts():
    assert kinds(watch.diff(snap(paused=True), snap(paused=False))) == ["pause-removed"]


def test_pause_removed_with_new_resume_marker_does_not_alert():
    assert watch.diff(snap(paused=True, resume=(1, 2)), snap(paused=False, resume=(3, 2))) == []


def test_pause_set_does_not_alert():
    assert watch.diff(snap(paused=False), snap(paused=True)) == []


# --- sampling the real state dir

def status(instances=(), others=(), paused=False):
    return {"instances": [{"name": n} for n in instances], "paused": paused,
            "others": [{"pid": p, "addr": a} for p, a in others]}


@pytest.fixture
def sampler(state_dir):
    return watch.Sampler(state_dir)


def test_sample_reads_status_fields(sampler):
    s = sampler.sample(status(["chrome"], [(5, "127.0.0.1:9333")], paused=True))
    assert s["instances"] == {"chrome"} and s["others"] == {(5, "127.0.0.1:9333")} and s["paused"] is True


def test_stop_marker_shows_in_next_sample(state_dir, sampler):
    watch.mark_stop(state_dir, "chrome")
    assert sampler.sample(status())["stopped"] == {"chrome"}


def test_old_stop_markers_are_ignored(state_dir):
    (state_dir / "stops").write_text("chrome 1000\n")
    assert watch.Sampler(state_dir).sample(status())["stopped"] == frozenset()


def test_stop_marker_file_stays_small(state_dir):
    for i in range(200):
        watch.mark_stop(state_dir, f"n{i}")
    assert len((state_dir / "stops").read_text().splitlines()) <= watch.STOPS_MAX


def test_resume_marker_changes_the_sampled_stamp(state_dir, sampler):
    before = sampler.sample(status())["resume"]
    watch.mark_resume(state_dir)
    assert sampler.sample(status())["resume"] != before


def test_whitelist_without_signature_is_not_flagged(state_dir, sampler):
    (state_dir / "whitelist").write_text("Page.navigate\n")
    assert sampler.sample(status())["whitelist"] is None


def test_whitelist_edit_outside_cli_is_flagged(state_dir, sampler):
    wl = Whitelist(state_dir / "whitelist", SEED)
    assert sampler.sample(status())["whitelist"] is None
    wl.add("Page.navigate")
    assert sampler.sample(status())["whitelist"] is None
    with open(state_dir / "whitelist", "a") as f:
        f.write("Runtime.evaluate\n")
    assert sampler.sample(status())["whitelist"] is not None


def test_whitelist_digest_is_cached_by_stat(state_dir, monkeypatch):
    Whitelist(state_dir / "whitelist", SEED)
    sm = watch.Sampler(state_dir)
    sm.sample(status())
    calls = []
    real = watch.rules_digest
    monkeypatch.setattr(watch, "rules_digest", lambda t: calls.append(1) or real(t))
    sm.sample(status())
    sm.sample(status())
    assert calls == []


# --- signatures written by gate and CLI

def test_rules_digest_ignores_comments_order_and_blank_lines():
    assert watch.rules_digest("# ttl A.b 5\nA.b\n\nC.d\n") == watch.rules_digest("C.d\nA.b\n")


def test_whitelist_add_and_remove_keep_signature(state_dir):
    wl = Whitelist(state_dir / "whitelist", SEED)
    assert watch.whitelist_tampered(state_dir / "whitelist") is None
    wl.add("Page.navigate")
    assert watch.whitelist_tampered(state_dir / "whitelist") is None
    wl.remove("Page.navigate")
    assert watch.whitelist_tampered(state_dir / "whitelist") is None


def test_ttl_expiry_rewrite_keeps_signature_when_clean(state_dir):
    now = [1000.0]
    wl = Whitelist(state_dir / "whitelist", SEED, now_fn=lambda: now[0])
    wl.add("Page.navigate")
    now[0] += 6 * 86400
    wl.allows("Page.navigate")
    assert "Page.navigate" not in (state_dir / "whitelist").read_text()
    assert watch.whitelist_tampered(state_dir / "whitelist") is None


def test_gate_rewrite_does_not_launder_a_tampered_whitelist(state_dir):
    now = [1000.0]
    wl = Whitelist(state_dir / "whitelist", SEED, now_fn=lambda: now[0])
    wl.add("Page.navigate")
    with open(state_dir / "whitelist", "a") as f:
        f.write("Runtime.evaluate\n")
    now[0] += 6 * 86400
    wl.allows("Page.navigate")   # TTL expiry makes the gate rewrite the file
    assert watch.whitelist_tampered(state_dir / "whitelist") is not None


def test_cli_resume_leaves_marker(state_dir, monkeypatch):
    from browser_handler.cli import state as cli_state
    monkeypatch.setattr(cli_state, "require_challenge", lambda what: None)
    (state_dir / "paused").write_text("")
    before = watch.Sampler(state_dir).sample(status(paused=True))["resume"]
    assert cli_state.resume([]) == 0
    assert not (state_dir / "paused").exists()
    assert watch.Sampler(state_dir).sample(status())["resume"] != before


def test_cli_whitelist_add_keeps_signature(state_dir, monkeypatch):
    from browser_handler.cli import state as cli_state
    monkeypatch.setattr(cli_state, "require_challenge", lambda what: None)
    cli_state.whitelist(["add", "Page.navigate"])
    assert watch.whitelist_tampered(state_dir / "whitelist") is None
