"""All settings come from environment variables (or a .env file)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        value = value.strip()
        if value[:1] in ("'", '"'):
            value = value[1:].split(value[0], 1)[0]
        else:
            value = "" if value.startswith("#") else value.split(" #", 1)[0].strip()  # trailing comments
        if value:
            os.environ.setdefault(key.strip(), value)


ROOT = Path(__file__).resolve().parent.parent
_load_dotenv(ROOT / ".env")


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).lower() in ("1", "true", "yes", "on")


@dataclass(frozen=True)
class Models:
    """Hosted open-source models on fal.ai. Change an ID here if fal renames one."""

    transcribe: str = os.getenv("CG_MODEL_TRANSCRIBE", "fal-ai/whisper")
    tts: str = os.getenv("CG_MODEL_TTS", "resemble-ai/chatterboxhd/text-to-speech")
    lipsync_video: str = os.getenv("CG_MODEL_LIPSYNC", "fal-ai/latentsync")
    photo_avatar: str = os.getenv("CG_MODEL_PHOTO_AVATAR", "fal-ai/infinitalk")
    llm: str = os.getenv("CG_MODEL_LLM", "claude-opus-5-5")
    image_fast: str = os.getenv("CG_MODEL_IMAGE_FAST", "fal-ai/flux/schnell")      # drafts
    image_best: str = os.getenv("CG_MODEL_IMAGE_BEST", "fal-ai/nano-banana")       # realistic stills
    image_edit: str = os.getenv("CG_MODEL_IMAGE_EDIT", "fal-ai/nano-banana/edit")  # scenes, clean-ups
    music: str = os.getenv("CG_MODEL_MUSIC", "cassetteai/music-generator")
    cutout: str = os.getenv("CG_MODEL_CUTOUT", "fal-ai/birefnet/v2/video")


@dataclass(frozen=True)
class Prices:
    """USD list prices used for estimates and the spend ledger. Check fal.ai/pricing."""

    llm_per_call: float = float(os.getenv("CG_PRICE_LLM_CALL", "0.10"))
    research_per_call: float = float(os.getenv("CG_PRICE_RESEARCH", "0.20"))  # web searches + reading
    learn_per_call: float = float(os.getenv("CG_PRICE_LEARN", "0.04"))  # one learning update
    director_per_call: float = float(os.getenv("CG_PRICE_DIRECTOR", "0.03"))  # one instruction
    captions_per_call: float = float(os.getenv("CG_PRICE_CAPTIONS", "0.03"))  # social captions for all platforms
    look_per_call: float = float(os.getenv("CG_PRICE_LOOK", "0.01"))  # describe a stock shot's look for a new presenter
    music_per_track: float = float(os.getenv("CG_PRICE_MUSIC", "0.03"))  # AI music, up to ~60s
    cutout_per_sec: float = float(os.getenv("CG_PRICE_CUTOUT_SEC", "0.02"))  # AI background removal
    image_fast: float = float(os.getenv("CG_PRICE_IMAGE_FAST", "0.003"))
    image_best: float = float(os.getenv("CG_PRICE_IMAGE_BEST", "0.04"))
    image_edit: float = float(os.getenv("CG_PRICE_IMAGE_EDIT", "0.04"))
    transcribe_per_call: float = float(os.getenv("CG_PRICE_TRANSCRIBE", "0.02"))
    tts_per_1k_chars: float = float(os.getenv("CG_PRICE_TTS_1K", "0.05"))
    lipsync_flat_upto_40s: float = float(os.getenv("CG_PRICE_LIPSYNC_FLAT", "0.20"))
    lipsync_per_sec_over_40: float = float(os.getenv("CG_PRICE_LIPSYNC_SEC", "0.005"))
    photo_avatar_per_sec: float = float(os.getenv("CG_PRICE_PHOTO_SEC", "0.20"))


@dataclass(frozen=True)
class Settings:
    data_dir: Path = Path(os.getenv("CG_DATA_DIR", str(ROOT / "data")))
    mock: bool = _bool("CG_MOCK", False)  # True: no paid API calls, local fakes
    starting_credit_usd: float = float(os.getenv("CG_STARTING_CREDIT_USD", "10"))
    # Per-provider starting credit (optional). Without them, CG_STARTING_CREDIT_USD goes to fal.ai.
    starting_credit_fal: float | None = float(os.environ["CG_STARTING_CREDIT_FAL"]) if os.getenv("CG_STARTING_CREDIT_FAL") else None
    starting_credit_anthropic: float = float(os.getenv("CG_STARTING_CREDIT_ANTHROPIC", "0") or 0)
    ffmpeg_threads: int = int(os.getenv("CG_FFMPEG_THREADS", "1"))  # keep low on a shared server
    max_job_usd: float = float(os.getenv("CG_MAX_JOB_USD", "10"))
    max_video_seconds: int = int(os.getenv("CG_MAX_VIDEO_SECONDS", "45"))
    width: int = int(os.getenv("CG_WIDTH", "720"))
    height: int = int(os.getenv("CG_HEIGHT", "1280"))
    base_url: str = os.getenv("CG_BASE_URL", "http://localhost:8000")
    # email
    smtp_host: str = os.getenv("SMTP_HOST", "smtp.gmail.com")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    notify_email: str = os.getenv("CG_NOTIFY_EMAIL", "")
    email_on_script_ready: bool = _bool("CG_EMAIL_ON_SCRIPT", True)
    # A birthday gift reveal the first time the app opens (blank CG_GIFT_TO turns it off). Write \n for a new line.
    gift_to: str = os.getenv("CG_GIFT_TO", "Oméa")
    gift_from: str = os.getenv("CG_GIFT_FROM", "Marvellous")
    gift_message: str = os.getenv("CG_GIFT_MESSAGE", (
        "I see how you have to combine different tools to make AI UGC, but stress is what I never want my love to go through....\n"
        "So I made you something.\n"
        "This little studio is all yours: say an idea however it comes out, and Umi helps you turn it into a video ad in minutes.\n"
        "Here's to your ideas, your work, and your best year yet."
    )).replace("\\n", "\n")
    models: Models = field(default_factory=Models)
    prices: Prices = field(default_factory=Prices)


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
