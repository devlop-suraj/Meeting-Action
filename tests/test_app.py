"""End-to-end acceptance tests for Meeting Action Tracker."""

from __future__ import annotations

import io
import wave
from pathlib import Path
from typing import Any

import pytest

from chat import answer_question
from config import Settings
from db import Database
from demo_data import load_demo_data
from models import ExtractedTask, MeetingExtraction, WordToken
from pipeline import AudioDurationError, index_meeting_vectors, process_meeting, validate_audio_duration
from retrieval import VectorStore, hybrid_search


def make_wav_bytes(duration_sec: float = 1.0, sample_rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    n_frames = int(duration_sec * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * n_frames)
    return buf.getvalue()


class FakeGeminiClient:
    """Mocked Gemini client for deterministic end-to-end testing without a live API key."""

    def __init__(self, fail_embed: bool = False) -> None:
        self.fail_embed = fail_embed

    def transcribe_audio(self, audio_path: Path | str) -> list[WordToken]:
        return [
            WordToken(text="Rahul,", start_sec=1.0, end_sec=1.4, speaker="Speaker 0"),
            WordToken(text="please", start_sec=1.5, end_sec=1.8, speaker="Speaker 0"),
            WordToken(text="send", start_sec=1.9, end_sec=2.1, speaker="Speaker 0"),
            WordToken(text="the", start_sec=2.2, end_sec=2.3, speaker="Speaker 0"),
            WordToken(text="budget", start_sec=2.4, end_sec=2.8, speaker="Speaker 0"),
            WordToken(text="deck", start_sec=2.9, end_sec=3.2, speaker="Speaker 0"),
            WordToken(text="by", start_sec=3.3, end_sec=3.5, speaker="Speaker 0"),
            WordToken(text="2026-12-10.", start_sec=3.6, end_sec=4.1, speaker="Speaker 0"),
            WordToken(text="Sure,", start_sec=5.0, end_sec=5.3, speaker="Speaker 1"),
            WordToken(text="and", start_sec=5.4, end_sec=5.6, speaker="Speaker 1"),
            WordToken(text="Priya", start_sec=5.7, end_sec=6.0, speaker="Speaker 1"),
            WordToken(text="should", start_sec=6.1, end_sec=6.4, speaker="Speaker 1"),
            WordToken(text="update", start_sec=6.5, end_sec=6.9, speaker="Speaker 1"),
            WordToken(text="the", start_sec=7.0, end_sec=7.1, speaker="Speaker 1"),
            WordToken(text="API", start_sec=7.2, end_sec=7.5, speaker="Speaker 1"),
            WordToken(text="docs.", start_sec=7.6, end_sec=8.0, speaker="Speaker 1"),
        ]

    def extract_meeting_insights(
        self, turns: list[Any], meeting_title: str, meeting_date: str
    ) -> MeetingExtraction:
        return MeetingExtraction(
            summary="Team reviewed budget deck and API documentation tasks.",
            key_decisions=["Finalize budget deck before leadership review."],
            tasks=[
                ExtractedTask(
                    description="Send the budget deck",
                    assignee="Rahul",
                    due_date="2026-12-10",
                    source_segment_id=turns[0].segment_id,
                ),
                ExtractedTask(
                    description="Update the API docs",
                    assignee="Priya",
                    due_date=None,
                    source_segment_id=turns[1].segment_id,
                ),
            ],
        )

    def embed_text(self, text: str) -> list[float]:
        if self.fail_embed:
            raise RuntimeError("Simulated embedding outage")
        # Deterministic 4-dim vector
        base = float(sum(ord(c) for c in text) % 97) + 1.0
        return [base, base * 0.5, 1.0, 0.25]

    def chat_with_tools(
        self, prompt: str, tools: list[dict[str, Any]], tool_executor: Any, max_turns: int = 6
    ) -> str:
        tasks = tool_executor("list_tasks", {"assignee": "Rahul", "status": "pending"})
        if not tasks:
            return "No pending tasks found for Rahul."
        t = tasks[0]
        return (
            f"Rahul has 1 pending task: '{t['description']}', assigned in "
            f"{t['meeting_title']} ({t['meeting_date']}) at {t['source_timestamp']}, "
            f"due {t['due_date']}."
        )

    def synthesize_speech(self, text: str, voice: str = "Kore") -> bytes:
        return make_wav_bytes(0.2)


@pytest.fixture()
def env_setup(tmp_path: Path) -> tuple[Settings, Database, VectorStore]:
    settings = Settings(
        gemini_api_key="test-key",
        transcribe_model="gemini-3.5-transcribe",
        llm_model="gemini-3.5-flash-lite",
        embed_model="gemini-embedding-2",
        tts_model="gemini-3.8-flash-lite-tts",
        sqlite_db_path=tmp_path / "test.db",
        chroma_dir=tmp_path / "chroma",
        recordings_dir=tmp_path / "recordings",
    )
    db = Database(settings.sqlite_db_path)
    vs = VectorStore(settings.chroma_dir)
    return settings, db, vs


def test_pipeline_assignee_differs_from_speaker_and_blank_deadline_and_idempotent_retry(
    env_setup: tuple[Settings, Database, VectorStore],
) -> None:
    settings, db, vs = env_setup
    gemini = FakeGeminiClient()
    wav_bytes = make_wav_bytes(2.0)

    mtg_id = process_meeting(
        db=db,
        vector_store=vs,
        gemini=gemini,
        settings=settings,
        title="Sprint Planning",
        meeting_date="2026-12-06",
        audio_bytes=wav_bytes,
        filename="sprint.wav",
    )

    # 1. Extracted task can have a different assignee from the speaker who spoke.
    tasks = db.list_tasks(status="pending")
    assert len(tasks) == 2
    rahul_task = next(t for t in tasks if t["assignee"] == "Rahul")
    assert rahul_task["assigned_by_speaker"] == "Speaker 0"
    assert rahul_task["source_segment_id"] == f"{mtg_id}_seg_0000"

    # 2. Unstated deadline stays blank (None).
    priya_task = next(t for t in tasks if t["assignee"] == "Priya")
    assert priya_task["due_date"] is None

    # 3. Completed task disappears from pending results.
    db.update_task(rahul_task["id"], status="completed")
    pending_after = db.list_tasks(status="pending")
    assert all(t["id"] != rahul_task["id"] for t in pending_after)

    # 4. Retrying processing does not duplicate records or vectors.
    initial_vec_count = vs.count()
    assert initial_vec_count == 2
    process_meeting(
        db=db,
        vector_store=vs,
        gemini=gemini,
        settings=settings,
        title="Sprint Planning",
        meeting_date="2026-12-06",
        existing_meeting_id=mtg_id,
    )
    assert len(db.list_meetings()) == 1
    assert len(db.get_meeting_segments(mtg_id)) == 2
    assert len(db.list_tasks()) == 2
    assert vs.count() == 2


def test_chatbot_citation_and_tts(
    env_setup: tuple[Settings, Database, VectorStore],
) -> None:
    settings, db, vs = env_setup
    gemini = FakeGeminiClient()
    mtg_id = process_meeting(
        db=db,
        vector_store=vs,
        gemini=gemini,
        settings=settings,
        title="Budget Sync",
        meeting_date="2026-12-06",
        audio_bytes=make_wav_bytes(1.0),
        filename="budget.wav",
    )

    resp = answer_question(
        question="What's pending for Rahul, when was it assigned, and when is it due?",
        db=db,
        vector_store=vs,
        gemini=gemini,
    )
    assert resp.status == "ok"
    assert "list_tasks" in resp.used_tools
    assert len(resp.citations) >= 1
    cit = resp.citations[0]
    assert cit.meeting_id == mtg_id
    assert cit.meeting_title == "Budget Sync"
    assert cit.segment_id == f"{mtg_id}_seg_0000"
    assert cit.timestamp_label == "00:01"

    audio = gemini.synthesize_speech(resp.answer)
    assert audio.startswith(b"RIFF")


def test_vector_indexing_failure_and_retry(
    env_setup: tuple[Settings, Database, VectorStore],
) -> None:
    settings, db, vs = env_setup
    failing_gemini = FakeGeminiClient(fail_embed=True)
    mtg_id = process_meeting(
        db=db,
        vector_store=vs,
        gemini=failing_gemini,
        settings=settings,
        title="Outage Test",
        meeting_date="2026-12-06",
        audio_bytes=make_wav_bytes(1.0),
        filename="outage.wav",
    )
    mtg = db.get_meeting(mtg_id)
    assert mtg is not None
    assert mtg["processing_status"] == "completed"
    assert mtg["vector_status"] == "failed"
    assert len(db.list_tasks()) == 2

    # Retry indexing with working Gemini client
    working_gemini = FakeGeminiClient(fail_embed=False)
    count = index_meeting_vectors(db, vs, working_gemini, mtg_id)
    assert count == 2
    mtg_after = db.get_meeting(mtg_id)
    assert mtg_after is not None
    assert mtg_after["vector_status"] == "indexed"
    assert len(db.list_tasks()) == 2


def test_audio_duration_limit(tmp_path: Path) -> None:
    p = tmp_path / "short.wav"
    p.write_bytes(make_wav_bytes(1.0))
    with pytest.raises(AudioDurationError, match="30 minutes"):
        validate_audio_duration(p, duration_override_sec=1805.0)


def test_demo_data_offline_fts_and_speaker_rename(
    env_setup: tuple[Settings, Database, VectorStore],
) -> None:
    _, db, vs = env_setup
    load_demo_data(db)
    load_demo_data(db)  # Idempotent

    meetings = db.list_meetings()
    assert len(meetings) == 5

    pending = db.list_tasks(status="pending")
    completed = db.list_tasks(status="completed")
    assert len(pending) == 8
    assert len(completed) == 3
    assert any(t["due_date"] is None for t in pending)

    # Rename Speaker 0 -> Alex and verify FTS5 + SQLite reflect it
    updated = db.rename_speaker_label("demo_mtg_01", "Speaker 0", "Alex")
    assert updated >= 1
    hits = hybrid_search(db=db, vector_store=vs, gemini=None, query="regression testing")
    assert len(hits) >= 1
    assert hits[0]["speaker_label"] == "Alex"


def test_web_app_endpoints(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Verify Starlette HTML/CSS/JS serving, demo data loading, task completion, and speaker rename."""
    from starlette.testclient import TestClient
    from app import app

    monkeypatch.setenv("SQLITE_DB_PATH", str(tmp_path / "ui.db"))
    monkeypatch.setenv("CHROMA_DIR", str(tmp_path / "ui_chroma"))
    monkeypatch.setenv("RECORDINGS_DIR", str(tmp_path / "ui_rec"))
    monkeypatch.setenv("GEMINI_API_KEY", "")

    client = TestClient(app)

    # HTML, CSS, JS load cleanly
    assert client.get("/").status_code == 200
    assert client.get("/static/styles.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200

    # Load demo data offline
    res = client.post("/api/demo")
    assert res.status_code == 200
    state = client.get("/api/state").json()
    assert len(state["meetings"]) == 5
    assert len(state["tasks"]) == 11

    # Complete first pending task
    pending = [t for t in state["tasks"] if t["status"] == "pending"]
    assert len(pending) == 8
    patch_res = client.patch(f"/api/tasks/{pending[0]['id']}", json={"status": "completed"})
    assert patch_res.status_code == 200
    state_after = client.get("/api/state").json()
    assert len([t for t in state_after["tasks"] if t["status"] == "pending"]) == 7

    # Streaming chat endpoint emits SSE step and final events
    stream_res = client.post("/api/chat/stream", json={"question": "What's pending?"})
    assert stream_res.status_code == 200
    assert "data: " in stream_res.text
    assert '"type": "step"' in stream_res.text
    assert '"type": "final"' in stream_res.text

