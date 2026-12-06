"""Starlette web server and REST API for Meeting Action Tracker."""

from __future__ import annotations

import json
import queue
import threading
from pathlib import Path
from typing import Any, Iterator

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from chat import answer_question
from config import Settings, get_settings
from db import Database
from demo_data import load_demo_data
from gemini_client import GeminiClient
from pipeline import AudioDurationError, index_meeting_vectors, process_meeting
from retrieval import VectorStore

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"


def _get_runtime() -> tuple[Settings, Database, VectorStore, GeminiClient | None]:
    settings = get_settings()
    db = Database(settings.sqlite_db_path)
    vector_store = VectorStore(settings.chroma_dir)
    gemini = GeminiClient(settings) if settings.gemini_api_key else None
    return settings, db, vector_store, gemini


async def index(request: Request) -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


async def api_state(request: Request) -> JSONResponse:
    settings, db, vector_store, gemini = _get_runtime()
    meetings = db.list_meetings()
    segments_by_meeting = {
        m["id"]: db.get_meeting_segments(m["id"]) for m in meetings
    }
    return JSONResponse(
        {
            "api_configured": gemini is not None,
            "vector_count": vector_store.count(),
            "tasks": db.list_tasks(),
            "events": db.list_events(date_range="upcoming"),
            "meetings": meetings,
            "segments_by_meeting": segments_by_meeting,
        }
    )


async def api_load_demo(request: Request) -> JSONResponse:
    _, db, vector_store, gemini = _get_runtime()
    res = load_demo_data(db)
    indexed = 0
    if gemini is not None:
        for m in db.list_meetings():
            if m["id"].startswith("demo_") and m["vector_status"] != "indexed":
                try:
                    indexed += index_meeting_vectors(db, vector_store, gemini, m["id"])
                except Exception:
                    pass
    return JSONResponse({"ok": True, "demo": res, "vectors_indexed": indexed})


async def api_update_task(request: Request) -> JSONResponse:
    task_id = int(request.path_params["task_id"])
    body: dict[str, Any] = await request.json()
    _, db, _, _ = _get_runtime()

    assignee = body.get("assignee")
    due_date = body.get("due_date")
    status = body.get("status")

    db.update_task(
        task_id,
        assignee=assignee,
        clear_assignee=(assignee is not None and not str(assignee).strip()),
        due_date=due_date,
        clear_due_date=(due_date is not None and not str(due_date).strip()),
        status=status,
    )
    return JSONResponse({"ok": True})


async def api_add_event(request: Request) -> JSONResponse:
    body: dict[str, Any] = await request.json()
    title = (body.get("title") or "").strip()
    event_date = (body.get("event_date") or "").strip()
    if not title or not event_date:
        return JSONResponse({"error": "Title and date are required."}, status_code=400)
    _, db, _, _ = _get_runtime()
    event_id = db.add_event(
        title=title,
        event_date=event_date,
        event_time=body.get("event_time") or "",
        notes=body.get("notes") or "",
    )
    return JSONResponse({"ok": True, "id": event_id})


async def api_rename_speaker(request: Request) -> JSONResponse:
    meeting_id = request.path_params["meeting_id"]
    body: dict[str, Any] = await request.json()
    old_label = (body.get("old_label") or "").strip()
    new_label = (body.get("new_label") or "").strip()
    if not old_label or not new_label:
        return JSONResponse({"error": "Both old_label and new_label are required."}, status_code=400)
    _, db, _, _ = _get_runtime()
    updated = db.rename_speaker_label(meeting_id, old_label, new_label)
    return JSONResponse({"ok": True, "updated": updated})


async def api_process_meeting(request: Request) -> JSONResponse:
    settings, db, vector_store, gemini = _get_runtime()
    if gemini is None:
        return JSONResponse(
            {"error": "GEMINI_API_KEY is required to process meeting audio."},
            status_code=400,
        )

    form = await request.form()
    title = str(form.get("title") or "").strip()
    meeting_date = str(form.get("meeting_date") or "").strip()
    existing_meeting_id = str(form.get("existing_meeting_id") or "").strip() or None
    audio_file = form.get("audio")

    if not title or not meeting_date:
        return JSONResponse({"error": "Title and meeting date are required."}, status_code=400)

    audio_bytes: bytes | None = None
    filename = "recording.wav"
    if audio_file is not None and hasattr(audio_file, "read"):
        audio_bytes = await audio_file.read()
        filename = getattr(audio_file, "filename", None) or "recording.wav"

    if audio_bytes is None and existing_meeting_id is None:
        return JSONResponse({"error": "Please provide an audio recording or file."}, status_code=400)

    try:
        meeting_id = process_meeting(
            db=db,
            vector_store=vector_store,
            gemini=gemini,
            settings=settings,
            title=title,
            meeting_date=meeting_date,
            audio_bytes=audio_bytes if audio_bytes else None,
            filename=filename,
            existing_meeting_id=existing_meeting_id,
        )
        return JSONResponse({"ok": True, "meeting_id": meeting_id})
    except AudioDurationError as exc:
        return JSONResponse({"error": str(exc)}, status_code=400)
    except Exception as exc:
        return JSONResponse({"error": f"Processing failed: {exc}"}, status_code=500)


async def api_retry_indexing(request: Request) -> JSONResponse:
    meeting_id = request.path_params["meeting_id"]
    _, db, vector_store, gemini = _get_runtime()
    if gemini is None:
        return JSONResponse({"error": "GEMINI_API_KEY is required for indexing."}, status_code=400)
    try:
        count = index_meeting_vectors(db, vector_store, gemini, meeting_id)
        return JSONResponse({"ok": True, "indexed_segments": count})
    except Exception as exc:
        return JSONResponse({"error": str(exc)}, status_code=500)


async def api_chat(request: Request) -> JSONResponse:
    body: dict[str, Any] = await request.json()
    question = (body.get("question") or "").strip()
    if not question:
        return JSONResponse({"error": "Question is required."}, status_code=400)
    _, db, vector_store, gemini = _get_runtime()
    resp = answer_question(
        question=question,
        db=db,
        vector_store=vector_store,
        gemini=gemini,
    )
    return JSONResponse(resp.model_dump())


async def api_chat_stream(request: Request) -> StreamingResponse:
    body: dict[str, Any] = await request.json()
    question = (body.get("question") or "").strip()
    if not question:
        return JSONResponse({"error": "Question is required."}, status_code=400)  # type: ignore[return-value]

    _, db, vector_store, gemini = _get_runtime()
    q: queue.Queue[dict[str, Any] | None] = queue.Queue()

    def worker() -> None:
        try:
            q.put({"type": "step", "label": "Connecting to Meeting Assistant & reading query..."})
            resp = answer_question(
                question=question,
                db=db,
                vector_store=vector_store,
                gemini=gemini,
                on_event=lambda ev: q.put(ev),
            )
            q.put({"type": "final", "response": resp.model_dump()})
        except Exception as exc:
            q.put({"type": "error", "error": str(exc)})
        finally:
            q.put(None)

    threading.Thread(target=worker, daemon=True).start()

    def event_stream() -> Iterator[str]:
        while True:
            item = q.get()
            if item is None:
                break
            yield f"data: {json.dumps(item)}\n\n"

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def api_tts(request: Request) -> Response:
    body: dict[str, Any] = await request.json()
    text = (body.get("text") or "").strip()
    if not text:
        return JSONResponse({"error": "Text is required."}, status_code=400)
    _, _, _, gemini = _get_runtime()
    if gemini is None:
        return JSONResponse({"error": "GEMINI_API_KEY is required for TTS."}, status_code=400)
    try:
        wav_bytes = gemini.synthesize_speech(text)
        return Response(content=wav_bytes, media_type="audio/wav")
    except Exception as exc:
        return JSONResponse({"error": f"TTS failed: {exc}"}, status_code=500)


routes = [
    Route("/", index),
    Route("/api/state", api_state, methods=["GET"]),
    Route("/api/demo", api_load_demo, methods=["POST"]),
    Route("/api/tasks/{task_id:int}", api_update_task, methods=["PATCH"]),
    Route("/api/events", api_add_event, methods=["POST"]),
    Route("/api/meetings/process", api_process_meeting, methods=["POST"]),
    Route("/api/meetings/{meeting_id}/retry-indexing", api_retry_indexing, methods=["POST"]),
    Route("/api/meetings/{meeting_id}/rename-speaker", api_rename_speaker, methods=["POST"]),
    Route("/api/chat", api_chat, methods=["POST"]),
    Route("/api/chat/stream", api_chat_stream, methods=["POST"]),
    Route("/api/tts", api_tts, methods=["POST"]),
    Mount("/static", app=StaticFiles(directory=str(STATIC_DIR)), name="static"),
]

app = Starlette(routes=routes)


if __name__ == "__main__":
    uvicorn.run("app:app", host="127.0.0.1", port=8000, reload=False)
