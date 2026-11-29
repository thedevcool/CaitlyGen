"""Burned-in text: captions in several styles, a hook title and an end card (free, via libass)."""
from __future__ import annotations

from pathlib import Path

from ..config import settings

ACCENT = "&H0000E5FF"   # warm yellow-orange highlight (ASS colours are &HAABBGGRR)
WHITE = "&H00FFFFFF"
BLACK = "&H00000000"


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def _cards(text: str, seconds: float, start: float, per_card: int):
    """Split a line into short cards, timed by character share."""
    words = text.split()
    if not words:
        return
    total = sum(len(w) + 1 for w in words)
    t = start
    for i in range(0, len(words), per_card):
        card = words[i:i + per_card]
        dur = seconds * sum(len(w) + 1 for w in card) / total
        yield t, t + dur, card
        t += dur


# Vector stickers (ASS drawings on a 100x100 grid): crisp at any size, no fonts or images needed.
SHAPES = {
    "arrow": "m 36 0 l 64 0 l 64 52 l 92 52 l 50 100 l 8 52 l 36 52",
    "circle": "m 50 0 b 78 0 100 22 100 50 b 100 78 78 100 50 100 b 22 100 0 78 0 50 b 0 22 22 0 50 0",
    "star": "m 50 0 l 62 35 l 100 36 l 70 59 l 81 96 l 50 74 l 19 96 l 30 59 l 0 36 l 38 35",
    "heart": "m 50 30 b 50 30 44 0 22 0 b 0 0 0 28 0 30 b 0 52 28 74 50 100 b 72 74 100 52 100 30 b 100 28 100 0 78 0 b 56 0 50 30 50 30",
    "check": "m 0 55 l 16 39 l 38 61 l 84 15 l 100 31 l 38 93",
    "sparkle": "m 50 0 b 54 34 66 46 100 50 b 66 54 54 66 50 100 b 46 66 34 54 0 50 b 34 46 46 34 50 0",
}
STICKER_COLOUR = {"arrow": "&H0000E5FF", "star": "&H0000E5FF", "heart": "&H004B4BFF", "check": "&H0066E08F",
                  "sparkle": "&H00FFFFFF", "circle": "&H00FFFFFF"}


def _sticker_line(start: float, end: float, kind: str, text: str, pos: str) -> str:
    W, H = settings.width, settings.height
    x = {"tl": 0.2, "tr": 0.8, "bl": 0.2, "br": 0.8, "center": 0.5}[pos] * W
    y = {"tl": 0.24, "tr": 0.24, "bl": 0.62, "br": 0.62, "center": 0.42}[pos] * H
    pop = "\\t(0,140,\\fscx{b}\\fscy{b})\\t(140,260,\\fscx{a}\\fscy{a})"
    if kind == "badge":  # text badges are wide: keep them inside the frame
        x = {"tl": 0.32, "tr": 0.68, "bl": 0.32, "br": 0.68, "center": 0.5}[pos] * W
        label = _esc(text or "NEW").upper()
        anim = pop.format(a=100, b=112)
        return (f"Dialogue: 2,{_ts(start)},{_ts(end)},Badge,,0,0,0,,{{\\an5\\pos({x:.0f},{y:.0f})\\frz-6"
                f"\\fscx60\\fscy60{anim}\\fad(0,120)}}{label}")
    size = int(W * 0.0022 * 100)  # ~22% of width
    scale = size  # drawing is 100 units; \fsc is a percentage
    anim = pop.format(a=scale, b=int(scale * 1.15))
    shape = SHAPES.get(kind, SHAPES["star"])
    colour = STICKER_COLOUR.get(kind, "&H00FFFFFF")
    if kind == "circle":  # a ring around something, not a disc
        style = f"\\1a&HFF&\\3c{colour}\\bord5"
    else:
        style = f"\\1c{colour}\\3c&H00000000\\bord3\\shad0"
    wiggle = "\\t(260,900,\\frz4)\\t(900,1500,\\frz-4)" if kind in ("arrow", "star", "sparkle", "heart") else ""
    return (f"Dialogue: 2,{_ts(start)},{_ts(end)},Shape,,0,0,0,,{{\\an5\\pos({x:.0f},{y:.0f})\\fscx10\\fscy10"
            f"{anim}{wiggle}{style}\\fad(0,120)\\p1}}{shape}{{\\p0}}")


def build_ass(timeline: list[tuple[str, float]], out: Path, style: str = "pop", position: str = "lower",
              hook_title: str = "", cta_text: str = "",
              stickers: list[tuple[float, float, str, str, str]] | None = None) -> Path:
    """timeline: (spoken text, seconds) per segment, in order."""
    W, H = settings.width, settings.height
    size = int(W * 0.075)
    align, margin_v = (5, 0) if position == "middle" else (2, int(H * 0.2))
    outline = max(3, size // 12)
    styles = {
        "pop": f"Style: Cap,DejaVu Sans,{size},{WHITE},{WHITE},{BLACK},&H64000000,-1,0,0,0,100,100,0,0,1,{outline},2,{align},60,60,{margin_v},1",
        "karaoke": f"Style: Cap,DejaVu Sans,{int(size*0.9)},{ACCENT},&H00FFFFFF,{BLACK},&H64000000,-1,0,0,0,100,100,0,0,1,{outline},2,{align},60,60,{margin_v},1",
        "clean": f"Style: Cap,DejaVu Sans,{int(size*0.72)},{WHITE},{WHITE},&H50000000,&H78000000,0,0,0,0,100,100,0,0,1,1,3,{align},70,70,{margin_v},1",
        "boxed": f"Style: Cap,DejaVu Sans,{int(size*0.75)},{WHITE},{WHITE},&H1A000000,&H1A000000,-1,0,0,0,100,100,0,0,3,14,0,{align},70,70,{margin_v},1",
    }
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
{styles.get(style, styles['pop'])}
Style: Title,DejaVu Sans,{int(size*0.95)},{BLACK},{BLACK},{WHITE},{WHITE},-1,0,0,0,100,100,0,0,3,18,0,8,70,70,{int(H*0.12)},1
Style: End,DejaVu Sans,{int(size*0.9)},{BLACK},{BLACK},{ACCENT},{ACCENT},-1,0,0,0,100,100,0,0,3,20,0,5,70,70,0,1
Style: Badge,DejaVu Sans,{int(size*1.1)},{BLACK},{BLACK},{ACCENT},{ACCENT},-1,0,0,0,100,100,0,0,3,16,0,5,0,0,0,1
Style: Shape,DejaVu Sans,20,{WHITE},{WHITE},{BLACK},{BLACK},0,0,0,0,100,100,0,0,1,3,0,5,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines: list[str] = []
    t0 = 0.0
    if style != "none":
        for text, seconds in timeline:
            if style == "pop":
                for a, b, card in _cards(text, seconds, t0, 3):
                    first, rest = _esc(card[0]).upper(), " ".join(_esc(w) for w in card[1:]).upper()
                    body = (f"{{\\fad(40,0)\\t(0,90,\\fscx108\\fscy108)\\t(90,160,\\fscx100\\fscy100)}}"
                            f"{{\\c{ACCENT}}}{first}{{\\c{WHITE}}} {rest}").rstrip()
                    lines.append(f"Dialogue: 0,{_ts(a)},{_ts(b)},Cap,,0,0,0,,{body}")
            elif style == "karaoke":
                for a, b, card in _cards(text, seconds, t0, 4):
                    total = sum(len(w) + 1 for w in card)
                    parts = [f"{{\\kf{max(1, int((b - a) * 100 * (len(w) + 1) / total))}}}{_esc(w).upper()}" for w in card]
                    lines.append(f"Dialogue: 0,{_ts(a)},{_ts(b)},Cap,,0,0,0,,{' '.join(parts)}")
            else:  # clean, boxed: calmer, sentence case, a few more words per card
                for a, b, card in _cards(text, seconds, t0, 5):
                    lines.append(f"Dialogue: 0,{_ts(a)},{_ts(b)},Cap,,0,0,0,,{{\\fad(60,60)}}{_esc(' '.join(card))}")
            t0 += seconds
    total = sum(s for _, s in timeline)
    if hook_title:
        lines.append(f"Dialogue: 1,{_ts(0.1)},{_ts(min(2.8, total))},Title,,0,0,0,,"
                     f"{{\\fad(120,200)\\t(0,180,\\fscx104\\fscy104)\\t(180,320,\\fscx100\\fscy100)}}{_esc(hook_title)}")
    if cta_text:
        lines.append(f"Dialogue: 1,{_ts(max(0, total - 2.6))},{_ts(total)},End,,0,0,0,,"
                     f"{{\\fad(180,0)\\t(0,200,\\fscx106\\fscy106)\\t(200,360,\\fscx100\\fscy100)}}{_esc(cta_text)}")
    for start, end, kind, text, pos in stickers or []:
        if kind != "none":
            lines.append(_sticker_line(start, end, kind, text, pos))
    out.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return out
