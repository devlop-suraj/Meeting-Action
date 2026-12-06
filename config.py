"""Application configuration loaded from environment variables."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

MAX_RECORDING_SECONDS = 30 * 60  # 30 minutes


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str | None
    transcribe_model: str
    llm_model: str
    embed_model: str
    tts_model: str
    sqlite_db_path: Path
    chroma_dir: Path
    recordings_dir: Path


def get_settings() -> Settings:
    """Load settings from environment variables with sensible defaults."""
    load_dotenv(override=False)
    raw_key = (os.getenv("GEMINI_API_KEY") or "").strip()
    api_key = raw_key if raw_key and raw_key != "your_gemini_api_key_here" else None

    sqlite_path = Path(os.getenv("SQLITE_DB_PATH", "data/meeting_tracker.db"))
    chroma_dir = Path(os.getenv("CHROMA_DIR", "data/chroma"))
    recordings_dir = Path(os.getenv("RECORDINGS_DIR", "data/recordings"))

    sqlite_path.parent.mkdir(parents=True, exist_ok=True)
    chroma_dir.mkdir(parents=True, exist_ok=True)
    recordings_dir.mkdir(parents=True, exist_ok=True)

    return Settings(
        gemini_api_key=api_key,
        transcribe_model=os.getenv("GEMINI_TRANSCRIBE_MODEL", "gemini-3.5-transcribe"),
        llm_model=os.getenv("GEMINI_LLM_MODEL", "gemini-3.5-flash-lite"),
        embed_model=os.getenv("GEMINI_EMBED_MODEL", "gemini-embedding-2"),
        tts_model=os.getenv("GEMINI_TTS_MODEL", "gemini-3.8-flash-lite-tts"),
        sqlite_db_path=sqlite_path,
        chroma_dir=chroma_dir,
        recordings_dir=recordings_dir,
    )
