"""View model of the approval dialog (design A): a pure display list built from the structured request and a
light/dark theme, drawn by the AppKit and tk renderers in osl.dialog.

Request keys: head, effect, details (list), level, level_text, always (None when "always" is not offered),
browser, site, method, session, color (hex). Missing keys render empty.

Items are dicts with a "kind" and a "tag":
  rect  x y w h fill                     rrect  x y w h r fill stroke (None = no border)
  oval  cx cy r fill                     text   x y text size bold family ("sans"|"mono") color anchor ("w"|"c"|"e")
  bar   x y w h r track fill fraction    button key x y w h r fill stroke (the hit rect; its kbd and label follow)
Text y is the vertical center. The first item is the window background.
"""
from browser_handler.colors import NO_COLOR, PALETTE

THEMES = {
    "light": {"bg": "#ffffff", "panel": "#f6f6f8", "text": "#1c1c1f", "muted": "#8a8a90", "chip": "#d6d6db",
              "button": "#f6f6f8", "button_border": "#d6d6db", "track": "#e5e5ea",
              "level_bg": "#fff1e7", "level_fg": "#a3470b", "level_border": "#f9c9a7"},
    "dark": {"bg": "#1c1c1e", "panel": "#2c2c2e", "text": "#f5f5f7", "muted": "#98989d", "chip": "#3a3a3d",
             "button": "#2c2c2e", "button_border": "#3a3a3d", "track": "#3a3a3d",
             "level_bg": "#3a2416", "level_fg": "#ffb27a", "level_border": "#5a3520"},
}
WHITE, DARK_TEXT = "#ffffff", "#1c1c1f"
LIGHT_COLORS = {PALETTE["yellow"], PALETTE["cyan"]}   # white text fails contrast on these
ELLIPSIS = "…"

W, PAD, STRIP = 460, 16, 6
HEADER_H, DOT_R = 16, 5
HEAD_SIZE, HEAD_LH, HEAD_LINES = 16, 21, 2
EFFECT_SIZE, EFFECT_LH, EFFECT_LINES = 13, 18, 3
DETAIL_SIZE, DETAIL_LH, DETAIL_LINES = 12, 17, 3
CHIP_SIZE, CHIP_H, CHIP_PAD, CHIP_GAP = 11, 20, 9, 6
METHOD_SIZE, METHOD_LH = 11, 15
CLOCK_SIZE, CLOCK_H, TRACK_H = 11, 14, 4
BTN_H, BTN_R, BTN_GAP, BTN_SIZE = 34, 8, 8, 12
KBD_SIZE, KBD_PAD, KBD_H, KBD_GAP = 10, 4, 15, 5
BUTTON_LABELS = {"N": "Deny", "Y": "Only this time"}


def measure(text, size, bold=False, family="sans"):
    """Approximate width in points; renderers may inject real font metrics. Errs wide so nothing overflows."""
    per = 0.62 if family == "mono" or bold else 0.56
    return len(text) * size * per


def clip(text, width, size, bold=False, family="sans", m=measure):
    """`text` cut with an ellipsis to fit `width`."""
    if m(text, size, bold, family) <= width:
        return text
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if m(text[:mid].rstrip() + ELLIPSIS, size, bold, family) <= width:
            lo = mid
        else:
            hi = mid - 1
    cut = text[:lo].rstrip() + ELLIPSIS
    return cut if m(cut, size, bold, family) <= width else ""


def wrap(text, width, size, bold=False, family="sans", lines=2, m=measure):
    """Word-wrap to at most `lines`; the last one is clipped with an ellipsis if text remains."""
    words, out = (text or "").split(), []
    while words and len(out) < lines:
        line = words.pop(0)
        while words and m(line + " " + words[0], size, bold, family) <= width:
            line += " " + words.pop(0)
        if len(out) == lines - 1 and words:
            line = clip(line + " " + " ".join(words), width, size, bold, family, m)
            words = []
        out.append(clip(line, width, size, bold, family, m))
    return out


def on_color(hex_color):
    """Text color on a button filled with the session color."""
    return DARK_TEXT if hex_color in LIGHT_COLORS else WHITE


def session_color(request):
    c = request.get("color") or ""
    return c if c in PALETTE.values() or c == NO_COLOR else NO_COLOR


def _keys(request):
    return ("N", "Y", "A") if request.get("always") else ("N", "Y")


def _label(request, key):
    if key == "A":
        a = request.get("always") or ""
        return a[:1].upper() + a[1:] + ("" if request.get("site") else " · any site")
    return BUTTON_LABELS[key]


def _text(x, y, text, size, color, tag, bold=False, family="sans", anchor="w"):
    return {"kind": "text", "x": x, "y": y, "text": text, "size": size, "bold": bold, "family": family,
            "color": color, "anchor": anchor, "tag": tag}


def _body(request, t, color, w, m):
    """Items from the header to the countdown, and the y where they end."""
    inner = w - 2 * PAD
    sc = []
    y = STRIP + 12
    cy = y + HEADER_H / 2
    sc.append({"kind": "oval", "cx": PAD + DOT_R, "cy": cy, "r": DOT_R, "fill": color, "tag": "dot"})
    x = PAD + 2 * DOT_R + 8
    name = clip(request.get("session") or "", inner * 0.45, 12, True, "sans", m)
    sc.append(_text(x, cy, name, 12, t["text"], "session", bold=True))
    x += m(name, 12, True, "sans") + 6
    parts = [p for p in (request.get("browser"), request.get("site")) if p]
    where = clip("· " + " · ".join(parts) if parts else "", w - PAD - x, 12, False, "sans", m)
    sc.append(_text(x, cy, where, 12, t["muted"], "where"))
    y += HEADER_H + 8
    for line in wrap(request.get("head"), inner, HEAD_SIZE, True, "sans", HEAD_LINES, m):
        sc.append(_text(PAD, y + HEAD_LH / 2, line, HEAD_SIZE, t["text"], "head", bold=True))
        y += HEAD_LH
    y += 4
    for line in wrap(request.get("effect"), inner, EFFECT_SIZE, False, "sans", EFFECT_LINES, m):
        sc.append(_text(PAD, y + EFFECT_LH / 2, line, EFFECT_SIZE, t["text"], "effect"))
        y += EFFECT_LH
    for d in (request.get("details") or [])[:DETAIL_LINES]:
        sc.append(_text(PAD, y + DETAIL_LH / 2, clip(d, inner, DETAIL_SIZE, False, "sans", m), DETAIL_SIZE,
                        t["muted"], "detail"))
        y += DETAIL_LH
    y += 8
    x = PAD
    chips = [("chip_level", request.get("level_text") or "", t["level_bg"], t["level_border"], t["level_fg"])]
    for tag, label, fill, stroke, fg in chips:
        if not label:
            continue
        label = clip(label, inner - 2 * CHIP_PAD, CHIP_SIZE, False, "sans", m)
        cw = m(label, CHIP_SIZE, False, "sans") + 2 * CHIP_PAD
        if x > PAD and x + cw > w - PAD:
            x, y = PAD, y + CHIP_H + CHIP_GAP
        sc.append({"kind": "rrect", "x": x, "y": y, "w": cw, "h": CHIP_H, "r": CHIP_H / 2, "fill": fill,
                   "stroke": stroke, "tag": tag})
        sc.append(_text(x + CHIP_PAD, y + CHIP_H / 2, label, CHIP_SIZE, fg, tag + "_text"))
        x += cw + CHIP_GAP
    y += CHIP_H + 10
    method = clip(request.get("method") or "", inner, METHOD_SIZE, False, "mono", m)
    sc.append(_text(PAD, y + METHOD_LH / 2, method, METHOD_SIZE, t["muted"], "method", family="mono"))
    y += METHOD_LH + 8
    return sc, y


def _clock(t, color, w, y, left, total, m):
    from browser_handler.osl.dialog import countdown_text   # lazy: dialog's renderers import this module
    cy = y + CLOCK_H / 2
    frac = 1.0 if left is None or not total else max(0.0, min(1.0, left / total))
    secs = (total or 0) if left is None else left
    label = countdown_text(secs)
    sc = [_text(PAD, cy, label, CLOCK_SIZE, t["muted"], "countdown")]
    x = PAD + max(m(countdown_text(0), CLOCK_SIZE, False, "sans"), m(label, CLOCK_SIZE, False, "sans")) + 8
    sc.append({"kind": "bar", "x": x, "y": cy - TRACK_H / 2, "w": max(0, w - PAD - x), "h": TRACK_H,
               "r": TRACK_H / 2, "track": t["track"], "fill": color, "fraction": frac, "tag": "bar"})
    return sc


def _buttons(request, t, color, w, y, m):
    keys = _keys(request)
    # Each button gets what its label needs; the spare width is shared equally (A can be the widest)
    avail = w - 2 * PAD - BTN_GAP * (len(keys) - 1)
    need = [m(k, KBD_SIZE, True, "mono") + 2 * KBD_PAD + KBD_GAP + 12 + m(_label(request, k), BTN_SIZE, False, "sans")
            for k in keys]
    spare = avail - sum(need)
    widths = [n + spare / len(keys) for n in need] if spare > 0 else [avail / len(keys)] * len(keys)
    sc = []
    x = PAD - BTN_GAP
    for k, bw in zip(keys, widths):
        x += BTN_GAP
        primary = k == "Y"
        fill, stroke = (color, color) if primary else (t["button"], t["button_border"])
        fg = on_color(color) if primary else t["text"]
        sc.append({"kind": "button", "key": k, "x": x, "y": y, "w": bw, "h": BTN_H, "r": BTN_R, "fill": fill,
                   "stroke": stroke, "tag": "button"})
        kw = m(k, KBD_SIZE, True, "mono") + 2 * KBD_PAD
        label = clip(_label(request, k), bw - kw - KBD_GAP - 12, BTN_SIZE, False, "sans", m)
        total = kw + KBD_GAP + m(label, BTN_SIZE, False, "sans")
        kx, cy = x + (bw - total) / 2, y + BTN_H / 2
        sc.append({"kind": "rrect", "x": kx, "y": cy - KBD_H / 2, "w": kw, "h": KBD_H, "r": 4, "fill": None,
                   "stroke": fg if primary else t["muted"], "tag": "kbd_" + k})
        sc.append(_text(kx + kw / 2, cy, k, KBD_SIZE, fg if primary else t["muted"], "key_" + k, bold=True,
                        family="mono", anchor="c"))
        sc.append(_text(kx + kw + KBD_GAP, cy, label, BTN_SIZE, fg, "label_" + k))
        x += bw
    return sc


def natural_size(request, width=W, measure=None):
    """(width, height) the content needs."""
    _, y = _body(request, THEMES["light"], NO_COLOR, width, measure or globals()["measure"])
    return width, int(round(y + CLOCK_H + 14 + BTN_H + PAD))


def scene(request, theme="light", size=None, left=None, total=None, measure=None):
    """Display list for `request` in `theme` ("light"|"dark"); `left`/`total` seconds drive the countdown.
    `size` (w, h) defaults to natural_size; extra height goes above the buttons."""
    m = measure or globals()["measure"]
    t = THEMES.get(theme, THEMES["light"])
    w, h = size or natural_size(request, measure=m)
    color = session_color(request)
    body, y = _body(request, t, color, w, m)
    sc = [{"kind": "rect", "x": 0, "y": 0, "w": w, "h": h, "fill": t["bg"], "tag": "bg"},
          {"kind": "rect", "x": 0, "y": 0, "w": w, "h": STRIP, "fill": color, "tag": "strip"}]
    sc += body + _clock(t, color, w, y, left, total, m)
    sc += _buttons(request, t, color, w, h - PAD - BTN_H, m)
    return sc


def hit(sc, x, y):
    """Key of the button under (x, y), or None."""
    for i in sc:
        if i["kind"] == "button" and i["x"] <= x <= i["x"] + i["w"] and i["y"] <= y <= i["y"] + i["h"]:
            return i["key"]
    return None
