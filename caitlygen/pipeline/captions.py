"""TikTok-style burned-in captions, timed from the script and the real audio lengths (free)."""
from __future__ import annotations

from pathlib import Path

from ..config import settings

WORDS_PER_CARD = 3


def _ts(t: float) -> str:
    t = max(0.0, t)
    h, rem = divmod(t, 3600)
    m, s = divmod(rem, 60)
    return f"{int(h)}:{int(m):02d}:{s:05.2f}"


def _esc(text: str) -> str:
    return text.replace("\\", "").replace("{", "(").replace("}", ")").replace("\n", " ")


def build_ass(timeline: list[tuple[str, float]], out: Path, highlight: str = "&H0000E5FF") -> Path:
    """timeline: (spoken text, seconds) per segment, in order."""
    W, H = settings.width, settings.height
    size = int(W * 0.075)
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 0

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,DejaVu Sans,{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,-1,0,0,0,100,100,0,0,1,{max(3, size // 12)},2,2,{int(W*0.08)},{int(W*0.08)},{int(H*0.22)},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    lines: list[str] = []
    t0 = 0.0
    for text, seconds in timeline:
        words = text.split()
        if not words:
            t0 += seconds
            continue
        total_chars = sum(len(w) + 1 for w in words)
        t = t0
        for i in range(0, len(words), WORDS_PER_CARD):
            card = words[i:i + WORDS_PER_CARD]
            share = sum(len(w) + 1 for w in card) / total_chars
            end = t + seconds * share
            # Pop-in, first word of each card highlighted.
            first, rest = _esc(card[0]).upper(), " ".join(_esc(w) for w in card[1:]).upper()
            body = f"{{\\fad(40,0)\\t(0,90,\\fscx108\\fscy108)\\t(90,160,\\fscx100\\fscy100)}}{{\\c{highlight}}}{first}{{\\c&H00FFFFFF}} {rest}".rstrip()
            lines.append(f"Dialogue: 0,{_ts(t)},{_ts(end)},Cap,,0,0,0,,{body}")
            t = end
        t0 += seconds
    out.write_text(header + "\n".join(lines) + "\n", encoding="utf-8")
    return out
