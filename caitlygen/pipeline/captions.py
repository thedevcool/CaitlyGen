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


def build_ass(timeline: list[tuple[str, float]], out: Path, style: str = "pop", position: str = "lower",
              hook_title: str = "", cta_text: str = "") -> Path:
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
    out.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return out
