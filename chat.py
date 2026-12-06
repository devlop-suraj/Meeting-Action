"""Chatbot orchestration with three read-only SQLite + hybrid RAG tools."""

from __future__ import annotations

from datetime import date
from typing import Any, Callable, Optional

from db import Database, format_timestamp
from gemini_client import GeminiClient
from models import ChatResponse, Citation
from retrieval import VectorStore, hybrid_search

CHAT_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "list_tasks",
        "description": (
            "List action items / tasks from SQLite, joined with their source meeting "
            "and exact source transcript segment (who assigned it and at what timestamp). "
            "Use this for questions about pending, overdue, or completed tasks and deadlines."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "assignee": {
                    "type": "string",
                    "description": "Filter by assignee name (case-insensitive substring). Omit for all.",
                },
                "status": {
                    "type": "string",
                    "enum": ["pending", "completed", "all"],
                    "description": "Filter by task status. Defaults to all.",
                },
                "date_range": {
                    "type": "string",
                    "description": (
                        "Optional filter: 'overdue', 'upcoming', 'no_deadline', 'today', "
                        "'this_week', 'YYYY-MM-DD', or 'YYYY-MM-DD..YYYY-MM-DD'."
                    ),
                },
            },
        },
    },
    {
        "type": "function",
        "name": "search_transcripts",
        "description": (
            "Hybrid search (FTS5 BM25 + ChromaDB semantic search) across meeting transcripts. "
            "Use this for open-ended questions about what was discussed or decided in meetings."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query describing the topic or keywords.",
                },
                "meeting_id": {
                    "type": "string",
                    "description": "Optional meeting ID to restrict search to one meeting.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "type": "function",
        "name": "list_events",
        "description": "List upcoming or scheduled events from SQLite.",
        "parameters": {
            "type": "object",
            "properties": {
                "date_range": {
                    "type": "string",
                    "description": (
                        "Optional filter: 'upcoming', 'today', 'this_week', "
                        "'YYYY-MM-DD', or 'YYYY-MM-DD..YYYY-MM-DD'."
                    ),
                },
            },
        },
    },
]


def answer_question(
    *,
    question: str,
    db: Database,
    vector_store: VectorStore,
    gemini: Optional[GeminiClient],
    on_event: Optional[Callable[[dict[str, Any]], None]] = None,
) -> ChatResponse:
    """Answer a user question using Gemini tool calling and verified SQLite citations."""
    if gemini is None:
        return ChatResponse(
            answer=(
                "Chatbot answers require a configured `GEMINI_API_KEY`. "
                "Add your key to `.env` and restart the app to ask natural-language questions."
            ),
            citations=[],
            used_tools=[],
            status="no_api_key",
        )

    collected_citations: dict[str, Citation] = {}
    used_tools: list[str] = []

    def emit(event: dict[str, Any]) -> None:
        if on_event:
            on_event(event)

    def _add_citation_from_task(task: dict[str, Any]) -> None:
        seg_id = task.get("source_segment_id")
        if not seg_id:
            return
        start_sec = float(task.get("source_start_sec") or 0.0)
        collected_citations[seg_id] = Citation(
            meeting_id=task["meeting_id"],
            meeting_title=task["meeting_title"],
            meeting_date=task["meeting_date"],
            segment_id=seg_id,
            start_sec=start_sec,
            timestamp_label=task.get("source_timestamp") or format_timestamp(start_sec),
            speaker_label=task.get("assigned_by_speaker") or "Speaker",
            excerpt=(task.get("source_text") or "")[:160],
        )

    def _add_citation_from_segment(seg: dict[str, Any]) -> None:
        seg_id = seg["segment_id"]
        start_sec = float(seg.get("start_sec") or 0.0)
        collected_citations[seg_id] = Citation(
            meeting_id=seg["meeting_id"],
            meeting_title=seg["meeting_title"],
            meeting_date=seg["meeting_date"],
            segment_id=seg_id,
            start_sec=start_sec,
            timestamp_label=seg.get("timestamp_label") or format_timestamp(start_sec),
            speaker_label=seg.get("speaker_label") or "Speaker",
            excerpt=(seg.get("text") or "")[:160],
        )

    def tool_executor(name: str, args: dict[str, Any]) -> Any:
        used_tools.append(name)
        if name == "list_tasks":
            filters = [f"{k}={v}" for k, v in args.items() if v]
            filter_txt = f" ({', '.join(filters)})" if filters else ""
            emit({"type": "step", "label": f"Searching SQLite tasks & deadlines{filter_txt}..."})
            rows = db.list_tasks(
                assignee=args.get("assignee"),
                status=args.get("status"),
                date_range=args.get("date_range"),
            )
            for r in rows:
                _add_citation_from_task(r)
            due_count = sum(1 for r in rows if r.get("due_date"))
            emit({
                "type": "step_done",
                "detail": f"Found {len(rows)} task(s), {due_count} with due dates & source segments",
            })
            return rows

        if name == "search_transcripts":
            q = args.get("query", "")
            emit({"type": "step", "label": f"Running hybrid search (FTS5 BM25 + ChromaDB) for “{q}”..."})
            hits = hybrid_search(
                db=db,
                vector_store=vector_store,
                gemini=gemini,
                query=q,
                meeting_id=args.get("meeting_id"),
                top_k=6,
            )
            for h in hits:
                _add_citation_from_segment(h)
            meetings_found = len({h["meeting_title"] for h in hits})
            emit({
                "type": "step_done",
                "detail": f"Matched {len(hits)} transcript turn(s) across {meetings_found} meeting(s)",
            })
            return hits

        if name == "list_events":
            emit({"type": "step", "label": "Checking upcoming events & dates in SQLite..."})
            rows = db.list_events(date_range=args.get("date_range"))
            emit({"type": "step_done", "detail": f"Found {len(rows)} scheduled event(s)"})
            return rows

        return {"error": f"Unknown tool: {name}"}

    today_str = date.today().isoformat()
    system_prompt = f"""You are the Meeting Action Tracker assistant. Today's date is {today_str}.
Use the provided read-only tools to answer questions about tasks, meetings, transcripts, and upcoming events.
Rules:
- Always call `list_tasks` for questions about tasks, assignees, pending items, or deadlines.
- Always call `search_transcripts` for open-ended questions about what was discussed or decided in meetings.
- Always call `list_events` for questions about upcoming events or schedule.
- Base your answer strictly on tool outputs. Include when a task was assigned (meeting title, date, and timestamp) and when it is due when available.
- Format your reply cleanly and concisely using short bullet points (avoid large `#` headers). Highlight task names, assignees, and due dates clearly.
- If a deadline or detail is missing or null, state clearly that it is not set or not found. Do not invent facts, meetings, or timestamps.

User Question: {question}"""

    try:
        answer = gemini.chat_with_tools(
            prompt=system_prompt,
            tools=CHAT_TOOLS,
            tool_executor=tool_executor,
            on_event=emit,
        )
    except TypeError:
        # Backward compatibility for simple mock clients without on_event parameter
        answer = gemini.chat_with_tools(
            prompt=system_prompt,
            tools=CHAT_TOOLS,
            tool_executor=tool_executor,
        )
    if not answer:
        answer = "I could not find relevant information in your meetings, tasks, or events."

    return ChatResponse(
        answer=answer,
        citations=list(collected_citations.values()),
        used_tools=used_tools,
        status="ok",
    )
