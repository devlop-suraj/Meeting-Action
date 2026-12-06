"""Meeting audio validation, turn grouping, extraction, and indexing pipeline."""

from __future__ import annotations

import contextlib
import re
import struct
import wave
from pathlib import Path
from typing import Callable, Optional

from config import MAX_RECORDING_SECONDS, Settings
from db import Database
from gemini_client import GeminiClient
from models import TranscriptTurn, WordToken
from retrieval import VectorStore


class AudioDurationError(ValueError):
    """Raised when an audio recording exceeds the 30-minute limit."""


def get_audio_duration_seconds(audio_path: Path) -> Optional[float]:
    """Best-effort pure-Python audio duration reader (WAV, OGG, FLAC, MP3)."""
    suffix = audio_path.suffix.lower()
    if suffix == ".wav":
        with contextlib.closing(wave.open(str(audio_path), "rb")) as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0:
                return frames / float(rate)
        return None

    data = audio_path.read_bytes()
    if suffix == ".flac" and len(data) >= 26 and data[:4] == b"fLaC":
        # STREAMINFO metadata block starts at byte 8; sample rate (20 bits) + channels (3) + bps (5) + total samples (36)
        sr_ch_bps_samples = int.from_bytes(data[18:26], "big")
        sample_rate = (sr_ch_bps_samples >> 44) & 0xFFFFF
        total_samples = sr_ch_bps_samples & 0xFFFFFFFFF
        if sample_rate > 0 and total_samples > 0:
            return total_samples / float(sample_rate)

    if suffix == ".ogg" and len(data) > 28:
        # Look for last OggS page granule position (48kHz Opus or Vorbis header rate)
        idx = data.rfind(b"OggS")
        if idx != -1 and idx + 14 <= len(data):
            granule = struct.unpack_from("<q", data, idx + 6)[0]
            if granule > 0:
                # Opus uses 48000 Hz granule clock; Vorbis sample rate is at byte 40 of first page
                sample_rate = 48000
                if b"vorbis" in data[:128]:
                    v_idx = data.find(b"vorbis")
                    if v_idx + 15 <= len(data):
                        sample_rate = struct.unpack_from("<I", data, v_idx + 11)[0] or 48000
                return granule / float(sample_rate)

    return None


def validate_audio_duration(
    audio_path: Path,
    duration_override_sec: Optional[float] = None,
    max_seconds: int = MAX_RECORDING_SECONDS,
) -> Optional[float]:
    """Ensure recording is at most 30 minutes; raise AudioDurationError otherwise."""
    duration = duration_override_sec
    if duration is None:
        try:
            duration = get_audio_duration_seconds(audio_path)
        except Exception:
            duration = None

    if duration is not None and duration > max_seconds:
        mins = duration / 60.0
        raise AudioDurationError(
            f"Recording is {mins:.1f} minutes long. "
            f"The initial version supports recordings up to {max_seconds // 60} minutes."
        )
    return duration


def _join_word_tokens(tokens: list[str]) -> str:
    """Join word tokens with natural spacing around punctuation."""
    text = ""
    for tok in tokens:
        t = tok.strip()
        if not t:
            continue
        if not text:
            text = t
        elif re.match(r"^[.,!?;:%)\]]+$", t) or t.startswith("'"):
            text += t
        else:
            text += " " + t
    return text


def group_words_into_turns(
    words: list[WordToken],
    meeting_id: str,
) -> list[TranscriptTurn]:
    """Group consecutive words from the same speaker into timestamped turns."""
    if not words:
        return []

    turns: list[TranscriptTurn] = []
    current_speaker = words[0].speaker
    current_start = words[0].start_sec
    current_end = words[0].end_sec
    current_tokens: list[str] = [words[0].text]

    for w in words[1:]:
        if w.speaker == current_speaker:
            current_tokens.append(w.text)
            current_end = max(current_end, w.end_sec)
        else:
            idx = len(turns)
            turns.append(
                TranscriptTurn(
                    segment_id=f"{meeting_id}_seg_{idx:04d}",
                    meeting_id=meeting_id,
                    turn_index=idx,
                    speaker_label=current_speaker,
                    start_sec=current_start,
                    end_sec=current_end,
                    text=_join_word_tokens(current_tokens),
                )
            )
            current_speaker = w.speaker
            current_start = w.start_sec
            current_end = w.end_sec
            current_tokens = [w.text]

    idx = len(turns)
    turns.append(
        TranscriptTurn(
            segment_id=f"{meeting_id}_seg_{idx:04d}",
            meeting_id=meeting_id,
            turn_index=idx,
            speaker_label=current_speaker,
            start_sec=current_start,
            end_sec=current_end,
            text=_join_word_tokens(current_tokens),
        )
    )
    return turns


def save_audio_file(
    audio_bytes: bytes,
    filename: str,
    recordings_dir: Path,
    meeting_id: str,
) -> Path:
    """Save uploaded or recorded audio bytes into data/recordings/."""
    recordings_dir.mkdir(parents=True, exist_ok=True)
    safe_name = re.sub(r"[^A-Za-z0-9._-]", "_", Path(filename).name) or "recording.wav"
    dest = recordings_dir / f"{meeting_id}_{safe_name}"
    dest.write_bytes(audio_bytes)
    return dest


def index_meeting_vectors(
    db: Database,
    vector_store: VectorStore,
    gemini: GeminiClient,
    meeting_id: str,
) -> int:
    """Embed and upsert all SQLite segments for a meeting into ChromaDB."""
    meeting = db.get_meeting(meeting_id)
    if not meeting:
        raise ValueError(f"Meeting {meeting_id} not found.")
    rows = db.get_meeting_segments(meeting_id)
    if not rows:
        db.update_meeting_status(meeting_id, vector_status="indexed", error_message="")
        return 0

    turns = [
        TranscriptTurn(
            segment_id=r["segment_id"],
            meeting_id=r["meeting_id"],
            turn_index=r["turn_index"],
            speaker_label=r["speaker_label"],
            start_sec=r["start_sec"],
            end_sec=r["end_sec"],
            text=r["text"],
        )
        for r in rows
    ]

    embeddings = [gemini.embed_text(t.text) for t in turns]
    vector_store.delete_meeting_vectors(meeting_id)
    vector_store.upsert_segments(
        turns=turns,
        embeddings=embeddings,
        meeting_date=meeting["meeting_date"],
    )
    db.update_meeting_status(meeting_id, vector_status="indexed", error_message="")
    return len(turns)


def process_meeting(
    *,
    db: Database,
    vector_store: VectorStore,
    gemini: GeminiClient,
    settings: Settings,
    title: str,
    meeting_date: str,
    audio_bytes: Optional[bytes] = None,
    filename: str = "recording.wav",
    existing_meeting_id: Optional[str] = None,
    duration_override_sec: Optional[float] = None,
    progress_cb: Optional[Callable[[str, float], None]] = None,
) -> str:
    """End-to-end idempotent meeting processing pipeline."""

    def report(msg: str, pct: float) -> None:
        if progress_cb:
            progress_cb(msg, pct)

    report("Saving audio and initializing meeting record...", 0.1)
    meeting_id = db.create_or_reuse_meeting(
        title=title.strip(),
        meeting_date=meeting_date.strip(),
        meeting_id=existing_meeting_id,
    )
    meeting = db.get_meeting(meeting_id)
    audio_path_str = meeting.get("audio_path") if meeting else None

    if audio_bytes is not None:
        saved_path = save_audio_file(
            audio_bytes=audio_bytes,
            filename=filename,
            recordings_dir=settings.recordings_dir,
            meeting_id=meeting_id,
        )
        audio_path_str = str(saved_path)
        db.create_or_reuse_meeting(
            title=title.strip(),
            meeting_date=meeting_date.strip(),
            audio_path=audio_path_str,
            meeting_id=meeting_id,
        )

    if not audio_path_str or not Path(audio_path_str).exists():
        db.update_meeting_status(
            meeting_id,
            processing_status="error",
            error_message="Audio file not found for processing.",
        )
        raise FileNotFoundError("Audio file not found for processing.")

    audio_path = Path(audio_path_str)

    try:
        report("Validating audio duration (max 30 minutes)...", 0.2)
        duration = validate_audio_duration(
            audio_path, duration_override_sec=duration_override_sec
        )
        if duration is not None:
            db.create_or_reuse_meeting(
                title=title.strip(),
                meeting_date=meeting_date.strip(),
                audio_path=audio_path_str,
                duration_sec=duration,
                meeting_id=meeting_id,
            )

        report("Transcribing audio with speaker diarization...", 0.4)
        words = gemini.transcribe_audio(audio_path)
        turns = group_words_into_turns(words, meeting_id=meeting_id)
        if not turns:
            raise ValueError("Transcription returned no speech segments.")

        report("Extracting summary, key decisions, and tasks...", 0.65)
        extraction = gemini.extract_meeting_insights(
            turns=turns,
            meeting_title=title.strip(),
            meeting_date=meeting_date.strip(),
        )

        report("Saving transcript, FTS5 index, and tasks to SQLite...", 0.8)
        db.replace_meeting_transcript(meeting_id, turns)
        db.replace_meeting_tasks(meeting_id, extraction.tasks)
        db.update_meeting_insights(
            meeting_id=meeting_id,
            summary=extraction.summary,
            key_decisions=extraction.key_decisions,
            processing_status="completed",
            error_message="",
        )
    except Exception as exc:
        db.update_meeting_status(
            meeting_id,
            processing_status="error",
            error_message=str(exc),
        )
        raise

    # Vector indexing happens after SQLite is safely committed.
    try:
        report("Indexing transcript embeddings in ChromaDB...", 0.92)
        index_meeting_vectors(db=db, vector_store=vector_store, gemini=gemini, meeting_id=meeting_id)
        report("Done!", 1.0)
    except Exception as exc:
        db.update_meeting_status(
            meeting_id,
            vector_status="failed",
            error_message=f"Vector indexing failed (SQLite data saved): {exc}",
        )

    return meeting_id
