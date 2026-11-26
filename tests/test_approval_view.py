import pytest

from browser_handler.colors import NO_COLOR, PALETTE
from browser_handler.osl import approval_view as av

RED = PALETTE["red"]


def req(**kw):
    r = {"head": "The assistant wants to run JavaScript on the page",
         "effect": "It can read and change anything you see there.", "details": ["Code: 1+1"],
         "level": "MEDIUM", "level_text": "■■□ Medium control", "always": "5 days",
         "browser": "Chrome", "site": "localhost:3000",
         "method": "Runtime.evaluate", "session": "browser-handler", "color": RED}
    r.update(kw)
    return r


def items(sc, kind=None, tag=None):
    return [i for i in sc if (kind is None or i["kind"] == kind) and (tag is None or i.get("tag") == tag)]


def one(sc, tag):
    found = items(sc, tag=tag)
    assert len(found) == 1, tag
    return found[0]


def texts(sc):
    return [i["text"] for i in items(sc, "text")]


def test_themes_have_the_same_tokens():
    assert set(av.THEMES) == {"light", "dark"}
    assert set(av.THEMES["light"]) == set(av.THEMES["dark"])
    for k in ("bg", "panel", "text", "muted", "chip", "button", "level_bg", "level_fg"):
        assert k in av.THEMES["light"]
    assert av.THEMES["light"]["bg"] != av.THEMES["dark"]["bg"]


@pytest.mark.parametrize("theme", ["light", "dark"])
def test_background_and_text_follow_the_theme(theme):
    t = av.THEMES[theme]
    sc = av.scene(req(), theme)
    w, h = av.natural_size(req())
    bg = sc[0]
    assert bg["kind"] == "rect" and bg["fill"] == t["bg"] and (bg["w"], bg["h"]) == (w, h)
    assert all(i["color"] == t["text"] for i in items(sc, tag="head"))
    assert one(sc, "method")["color"] == t["muted"] and one(sc, "method")["family"] == "mono"
    assert one(sc, "chip_level")["fill"] == t["level_bg"]
    assert one(sc, "chip_level_text")["color"] == t["level_fg"]


def test_session_color_on_strip_dot_bar_and_y_button():
    sc = av.scene(req(), "light", left=30, total=60)
    strip = one(sc, "strip")
    assert (strip["x"], strip["y"], strip["h"], strip["fill"]) == (0, 0, av.STRIP, RED)
    assert strip["w"] == av.natural_size(req())[0]
    assert one(sc, "dot")["fill"] == RED
    bar = one(sc, "bar")
    assert bar["fill"] == RED and bar["fraction"] == pytest.approx(0.5)
    y = [b for b in items(sc, "button") if b["key"] == "Y"][0]
    assert y["fill"] == RED and one(sc, "label_Y")["color"] == "#ffffff"
    n = [b for b in items(sc, "button") if b["key"] == "N"][0]
    assert n["fill"] == av.THEMES["light"]["button"]


@pytest.mark.parametrize("name", ["yellow", "cyan"])
def test_light_session_colors_get_dark_button_text(name):
    sc = av.scene(req(color=PALETTE[name]), "dark")
    assert one(sc, "label_Y")["color"] == av.DARK_TEXT


def test_non_session_is_gray():
    sc = av.scene(req(color=NO_COLOR, session="chrome"), "light")
    assert one(sc, "strip")["fill"] == one(sc, "dot")["fill"] == NO_COLOR
    assert "chrome" in texts(sc)


def test_missing_or_bad_color_falls_back_to_gray():
    assert one(av.scene(req(color=""), "light"), "strip")["fill"] == NO_COLOR
    assert one(av.scene(req(color="red"), "light"), "strip")["fill"] == NO_COLOR


def test_header_and_content_texts():
    sc = av.scene(req(), "light", left=45, total=60)
    t = texts(sc)
    assert "browser-handler" in t and "· Chrome · localhost:3000" in t
    assert " ".join(i["text"] for i in items(sc, tag="head")) == "The assistant wants to run JavaScript on the page"
    assert "■■□ Medium control" in t and not any("Always" in x for x in t)
    assert not items(sc, tag="chip_duration")
    assert "Runtime.evaluate" in t and "Code: 1+1" in t
    assert "Auto-deny in 0:45" in t


def test_header_without_site():
    assert "· Chrome" in texts(av.scene(req(site=""), "light"))


def test_three_buttons_with_keys_in_order_inside_the_window():
    sc = av.scene(req(), "light")
    w, h = av.natural_size(req())
    bs = items(sc, "button")
    assert [b["key"] for b in bs] == ["N", "Y", "A"]
    assert [one(sc, "label_" + k)["text"] for k in "NYA"] == ["Deny", "Only this time", "5 days"]
    assert [one(sc, "key_" + k)["text"] for k in "NYA"] == ["N", "Y", "A"]
    for a, b in zip(bs, bs[1:]):
        assert a["x"] + a["w"] < b["x"]
    for b in bs:
        assert 0 <= b["x"] and b["x"] + b["w"] <= w and 0 <= b["y"] and b["y"] + b["h"] <= h


def test_hit_test_finds_the_button_key():
    sc = av.scene(req(), "light")
    for b in items(sc, "button"):
        assert av.hit(sc, b["x"] + b["w"] / 2, b["y"] + b["h"] / 2) == b["key"]
    assert av.hit(sc, 1, 1) is None


def test_no_always_means_two_buttons():
    sc = av.scene(req(always=None), "light")
    assert [b["key"] for b in items(sc, "button")] == ["N", "Y"]
    assert "Asked every time" not in texts(sc)


def test_always_button_shows_any_site_scope():
    assert "5 days" in texts(av.scene(req(), "light"))
    assert "5 days · any site" in texts(av.scene(req(site=""), "light"))


def test_until_removed_label_is_capitalized():
    sc = av.scene(req(always="until removed"), "light")
    assert one(sc, "label_A")["text"] == "Until removed"


def test_bar_fraction_clamped_and_full_without_countdown():
    assert one(av.scene(req(), "light"), "bar")["fraction"] == 1
    assert one(av.scene(req(), "light", left=-3, total=60), "bar")["fraction"] == 0
    assert one(av.scene(req(), "light", left=90, total=60), "bar")["fraction"] == 1


def _fits(sc, w):
    for t in items(sc, "text"):
        tw = av.measure(t["text"], t["size"], t["bold"], t["family"])
        left = {"w": t["x"], "c": t["x"] - tw / 2, "e": t["x"] - tw}[t["anchor"]]
        assert left >= 0 and left + tw <= w - av.PAD + 0.01, t


def test_long_texts_are_clipped_not_overflowing():
    long = req(head="The assistant wants to " + "do a very long thing " * 20, site="a" * 200 + ".example.com",
               session="s" * 120, effect="word " * 200, method="Domain." + "x" * 200,
               details=["Code: " + "y" * 400])
    sc = av.scene(long, "dark")
    w, h = av.natural_size(long)
    _fits(sc, w)
    head = items(sc, tag="head")
    assert 1 <= len(head) <= av.HEAD_LINES and head[-1]["text"].endswith("…")
    assert one(sc, "method")["text"].endswith("…")
    assert any(t.endswith("…") for t in texts(sc) if "a" * 20 in t)
    assert len(items(sc, tag="effect")) <= av.EFFECT_LINES
    assert items(sc, "button")[-1]["y"] + items(sc, "button")[-1]["h"] <= h


def test_injected_measure_is_used():
    sc = av.scene(req(), "light", measure=lambda text, size, bold, family: 1000 if len(text) > 3 else 1)
    assert one(sc, "method")["text"] == "Ru…"


def test_size_override_places_buttons_at_the_bottom():
    w, h = av.natural_size(req())
    sc = av.scene(req(), "light", size=(w, h + 40))
    b = items(sc, "button")[0]
    assert b["y"] + b["h"] == h + 40 - av.PAD
    assert sc[0]["h"] == h + 40


def test_on_color_contrast():
    assert av.on_color(PALETTE["red"]) == "#ffffff"
    assert av.on_color(PALETTE["yellow"]) == av.DARK_TEXT
    assert av.on_color(PALETTE["cyan"]) == av.DARK_TEXT
    assert av.on_color(NO_COLOR) == "#ffffff"
