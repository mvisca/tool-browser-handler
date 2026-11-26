"""Session colors: palette, Chrome theme in the profile Preferences, free-color assignment."""
import json
import os
import threading

import pytest

from browser_handler import colors as c


def test_chrome_int_signed_argb():
    assert c.chrome_int("#e5484d") == -1750963
    for hx in c.PALETTE.values():
        v = c.chrome_int(hx)
        assert -2**31 <= v < 0


def test_palette_order_and_no_color():
    assert list(c.PALETTE) == ["red", "orange", "yellow", "green", "blue", "purple", "pink", "cyan"]
    assert c.NO_COLOR == "#8b8d98"


def prefs(profile):
    return json.loads((profile / "Default" / "Preferences").read_text())


def test_write_theme_creates_default_dir(tmp_path):
    c.write_theme(tmp_path / "p", "blue")
    p = prefs(tmp_path / "p")
    assert p["browser"]["theme"] == {"user_color2": c.chrome_int("#0090ff"), "color_variant2": 1}
    assert p["extensions"]["theme"]["id"] == "user_color_theme_id"


def test_write_theme_keeps_unrelated_keys(tmp_path):
    d = tmp_path / "Default"
    d.mkdir()
    (d / "Preferences").write_text(json.dumps({
        "profile": {"name": "x"}, "browser": {"window_placement": {"top": 1}, "theme": {"other": 7}},
        "extensions": {"settings": {"a": 1}}}))
    c.write_theme(tmp_path, "red")
    p = prefs(tmp_path)
    assert p["profile"] == {"name": "x"}
    assert p["browser"]["window_placement"] == {"top": 1}
    assert p["browser"]["theme"]["other"] == 7
    assert p["browser"]["theme"]["user_color2"] == -1750963
    assert p["extensions"]["settings"] == {"a": 1}
    assert p["extensions"]["theme"]["id"] == "user_color_theme_id"


@pytest.mark.parametrize("content", ["{not json", "[1, 2]", '{"browser": 5, "extensions": "x"}'])
def test_write_theme_survives_corrupt(tmp_path, content):
    d = tmp_path / "Default"
    d.mkdir()
    (d / "Preferences").write_text(content)
    c.write_theme(tmp_path, "green")
    assert prefs(tmp_path)["browser"]["theme"]["user_color2"] == c.chrome_int("#30a46c")


def test_write_theme_atomic(tmp_path, monkeypatch):
    calls = []
    real = os.replace
    monkeypatch.setattr(c.os, "replace", lambda a, b: (calls.append((str(a), str(b))), real(a, b)))
    c.write_theme(tmp_path, "pink")
    assert len(calls) == 1 and calls[0][1] == str(tmp_path / "Default" / "Preferences")
    assert os.listdir(tmp_path / "Default") == ["Preferences"]


def record(data, inst, name):
    (data / inst).mkdir(parents=True, exist_ok=True)
    (data / inst / c.RECORD).write_text(name)


def test_read_frame_color(tmp_path):
    assert c.read_frame_color(tmp_path / "none") == ""
    record(tmp_path, "a", "blue\n")
    assert c.read_frame_color(tmp_path / "a") == "blue"
    record(tmp_path, "b", "chartreuse")
    assert c.read_frame_color(tmp_path / "b") == ""


def test_real_color_wins_and_is_recorded(tmp_path):
    record(tmp_path, "s1", "green")
    assert c.frame_color(tmp_path, "s1", [], "purple") == "purple"
    assert c.read_frame_color(tmp_path / "s1") == "purple"


def test_free_color_skips_live_ones(tmp_path):
    record(tmp_path, "a", "red")
    record(tmp_path, "b", "orange")
    assert c.frame_color(tmp_path, "new", ["a", "b"], "") == "yellow"
    assert c.read_frame_color(tmp_path / "new") == "yellow"


def test_invalid_real_is_ignored(tmp_path):
    assert c.frame_color(tmp_path, "new", [], "default") == "red"


def test_dead_instances_ignored(tmp_path):
    record(tmp_path, "dead", "red")
    record(tmp_path, "live", "orange")
    assert c.frame_color(tmp_path, "new", ["live"], "") == "red"


def test_stable_for_same_instance(tmp_path):
    record(tmp_path, "a", "red")
    first = c.frame_color(tmp_path, "me", ["a"], "")
    record(tmp_path, "b", "orange")
    assert c.frame_color(tmp_path, "me", ["a", "b", "me"], "") == first == "orange"


def test_all_taken_least_used(tmp_path):
    live = []
    for i, name in enumerate(c.PALETTE):
        for j in range(1 if name in ("green", "cyan") else 2):
            record(tmp_path, f"{name}{j}", name)
            live.append(f"{name}{j}")
    assert c.frame_color(tmp_path, "new", live + ["new"], "") == "green"


def test_concurrent_assignments_differ(tmp_path):
    names = [f"i{n}" for n in range(6)]
    out = {}
    barrier = threading.Barrier(len(names))

    def run(n):
        barrier.wait()
        out[n] = c.frame_color(tmp_path, n, names, "")

    ts = [threading.Thread(target=run, args=(n,)) for n in names]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert len(set(out.values())) == len(names)
    assert not (tmp_path / ".colors.lock").exists()


def test_stale_lock_removed(tmp_path):
    lock = tmp_path / ".colors.lock"
    lock.write_text("")
    old = os.path.getmtime(lock) - 60
    os.utime(lock, (old, old))
    assert c.frame_color(tmp_path, "x", [], "") == "red"
    assert not lock.exists()
