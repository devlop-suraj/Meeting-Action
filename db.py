"""SQLite + FTS5 storage layer for Meeting Action Tracker."""

from __future__ import annotations

import json
import re
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

from models import ExtractedTask, TranscriptTurn


def format_timestamp(seconds: float) -> str:
    """Format seconds into MM:SS or HH:MM:SS."""
    total = max(0, int(round(seconds)))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours > 0:
        return f"{hours:02d}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _sanitize_fts_query(raw_query: str) -> str:
    """Convert natural-language query into a safe FTS5 OR/AND token query."""
    tokens = re.findall(r"[A-Za-z0-9_]+", raw_query.strip())
    if not tokens:
        return ""
    return " OR ".join(f'"{tok}"' for tok in tokens)


class Database:
    """Thread-safe SQLite + FTS5 wrapper (SQLite is the source of truth)."""

    def __init__(self, db_path: Path | str) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS meetings (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    meeting_date TEXT NOT NULL,
                    audio_path TEXT,
                    duration_sec REAL,
                    summary TEXT DEFAULT '',
                    key_decisions TEXT DEFAULT '[]',
                    processing_status TEXT DEFAULT 'pending',
                    vector_status TEXT DEFAULT 'pending',
                    error_message TEXT DEFAULT '',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS transcript_segments (
                    segment_id TEXT PRIMARY KEY,
                    meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                    turn_index INTEGER NOT NULL,
                    speaker_label TEXT NOT NULL,
                    start_sec REAL NOT NULL,
                    end_sec REAL NOT NULL,
                    text TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_segments_meeting
                    ON transcript_segments(meeting_id, turn_index);

                CREATE TABLE IF NOT EXISTS tasks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    meeting_id TEXT NOT NULL REFERENCES meetings(id) ON DELETE CASCADE,
                    source_segment_id TEXT REFERENCES transcript_segments(segment_id) ON DELETE SET NULL,
                    description TEXT NOT NULL,
                    assignee TEXT,
                    due_date TEXT,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_tasks_status_due
                    ON tasks(status, due_date);

                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    title TEXT NOT NULL,
                    event_date TEXT NOT NULL,
                    event_time TEXT DEFAULT '',
                    notes TEXT DEFAULT '',
                    meeting_id TEXT REFERENCES meetings(id) ON DELETE SET NULL,
                    created_at TEXT NOT NULL
                );

                CREATE VIRTUAL TABLE IF NOT EXISTS transcript_fts USING fts5(
                    segment_id UNINDEXED,
                    meeting_id UNINDEXED,
                    speaker_label,
                    text
                );
                """
            )

    # ------------------------------------------------------------------
    # Meetings
    # ------------------------------------------------------------------
    def create_or_reuse_meeting(
        self,
        title: str,
        meeting_date: str,
        audio_path: Optional[str] = None,
        duration_sec: Optional[float] = None,
        meeting_id: Optional[str] = None,
    ) -> str:
        mid = meeting_id or f"mtg_{uuid.uuid4().hex[:10]}"
        now = _utc_now_iso()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM meetings WHERE id = ?", (mid,)
            ).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE meetings
                    SET title = ?,
                        meeting_date = ?,
                        audio_path = COALESCE(?, audio_path),
                        duration_sec = COALESCE(?, duration_sec),
                        error_message = ''
                    WHERE id = ?
                    """,
                    (title, meeting_date, audio_path, duration_sec, mid),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO meetings (
                        id, title, meeting_date, audio_path, duration_sec,
                        processing_status, vector_status, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'pending', 'pending', ?)
                    """,
                    (mid, title, meeting_date, audio_path, duration_sec, now),
                )
        return mid

    def update_meeting_insights(
        self,
        meeting_id: str,
        summary: str,
        key_decisions: list[str],
        processing_status: str = "completed",
        error_message: str = "",
    ) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE meetings
                SET summary = ?,
                    key_decisions = ?,
                    processing_status = ?,
                    error_message = ?
                WHERE id = ?
                """,
                (
                    summary,
                    json.dumps(key_decisions),
                    processing_status,
                    error_message,
                    meeting_id,
                ),
            )

    def update_meeting_status(
        self,
        meeting_id: str,
        processing_status: Optional[str] = None,
        vector_status: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> None:
        updates: list[str] = []
        params: list[Any] = []
        if processing_status is not None:
            updates.append("processing_status = ?")
            params.append(processing_status)
        if vector_status is not None:
            updates.append("vector_status = ?")
            params.append(vector_status)
        if error_message is not None:
            updates.append("error_message = ?")
            params.append(error_message)
        if not updates:
            return
        params.append(meeting_id)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE meetings SET {', '.join(updates)} WHERE id = ?",
                params,
            )

    def list_meetings(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM meetings
                ORDER BY meeting_date DESC, created_at DESC
                """
            ).fetchall()
        return [self._row_to_meeting(r) for r in rows]

    def get_meeting(self, meeting_id: str) -> Optional[dict[str, Any]]:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM meetings WHERE id = ?", (meeting_id,)
            ).fetchone()
        return self._row_to_meeting(row) if row else None

    @staticmethod
    def _row_to_meeting(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["key_decisions"] = json.loads(d.get("key_decisions") or "[]")
        except json.JSONDecodeError:
            d["key_decisions"] = []
        return d

    # ------------------------------------------------------------------
    # Transcript Segments + FTS5
    # ------------------------------------------------------------------
    def replace_meeting_transcript(
        self, meeting_id: str, turns: list[TranscriptTurn]
    ) -> None:
        """Replace all segments and FTS5 entries for a meeting (idempotent)."""
        with self.connect() as conn:
            conn.execute(
                "DELETE FROM transcript_fts WHERE meeting_id = ?", (meeting_id,)
            )
            conn.execute(
                "DELETE FROM transcript_segments WHERE meeting_id = ?", (meeting_id,)
            )
            for t in turns:
                conn.execute(
                    """
                    INSERT INTO transcript_segments (
                        segment_id, meeting_id, turn_index, speaker_label,
                        start_sec, end_sec, text
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        t.segment_id,
                        meeting_id,
                        t.turn_index,
                        t.speaker_label,
                        t.start_sec,
                        t.end_sec,
                        t.text,
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO transcript_fts (
                        segment_id, meeting_id, speaker_label, text
                    ) VALUES (?, ?, ?, ?)
                    """,
                    (t.segment_id, meeting_id, t.speaker_label, t.text),
                )

    def get_meeting_segments(self, meeting_id: str) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT s.*, m.title AS meeting_title, m.meeting_date
                FROM transcript_segments s
                JOIN meetings m ON m.id = s.meeting_id
                WHERE s.meeting_id = ?
                ORDER BY s.turn_index ASC
                """,
                (meeting_id,),
            ).fetchall()
        results = []
        for r in rows:
            d = dict(r)
            d["timestamp_label"] = format_timestamp(d["start_sec"])
            results.append(d)
        return results

    def get_segments_by_ids(self, segment_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not segment_ids:
            return {}
        placeholders = ",".join("?" for _ in segment_ids)
        with self.connect() as conn:
            rows = conn.execute(
                f"""
                SELECT s.*, m.title AS meeting_title, m.meeting_date
                FROM transcript_segments s
                JOIN meetings m ON m.id = s.meeting_id
                WHERE s.segment_id IN ({placeholders})
                """,
                segment_ids,
            ).fetchall()
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            d = dict(r)
            d["timestamp_label"] = format_timestamp(d["start_sec"])
            out[d["segment_id"]] = d
        return out

    def rename_speaker_label(
        self, meeting_id: str, old_label: str, new_label: str
    ) -> int:
        new_clean = new_label.strip()
        if not new_clean or old_label == new_clean:
            return 0
        with self.connect() as conn:
            cur = conn.execute(
                """
                UPDATE transcript_segments
                SET speaker_label = ?
                WHERE meeting_id = ? AND speaker_label = ?
                """,
                (new_clean, meeting_id, old_label),
            )
            conn.execute(
                """
                UPDATE transcript_fts
                SET speaker_label = ?
                WHERE meeting_id = ? AND speaker_label = ?
                """,
                (new_clean, meeting_id, old_label),
            )
        return cur.rowcount

    def search_fts(
        self, query: str, meeting_id: Optional[str] = None, limit: int = 8
    ) -> list[dict[str, Any]]:
        """Keyword search using SQLite FTS5 and BM25 ranking."""
        fts_query = _sanitize_fts_query(query)
        if not fts_query:
            return []
        sql = """
            SELECT
                s.segment_id,
                s.meeting_id,
                s.turn_index,
                s.speaker_label,
                s.start_sec,
                s.end_sec,
                s.text,
                m.title AS meeting_title,
                m.meeting_date,
                bm25(transcript_fts) AS bm25_score
            FROM transcript_fts
            JOIN transcript_segments s ON s.segment_id = transcript_fts.segment_id
            JOIN meetings m ON m.id = s.meeting_id
            WHERE transcript_fts MATCH ?
        """
        params: list[Any] = [fts_query]
        if meeting_id:
            sql += " AND s.meeting_id = ?"
            params.append(meeting_id)
        sql += " ORDER BY bm25_score ASC LIMIT ?"
        params.append(limit)

        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        results = []
        for r in rows:
            d = dict(r)
            d["timestamp_label"] = format_timestamp(d["start_sec"])
            results.append(d)
        return results

    # ------------------------------------------------------------------
    # Tasks
    # ------------------------------------------------------------------
    def replace_meeting_tasks(
        self, meeting_id: str, tasks: list[ExtractedTask]
    ) -> None:
        """Replace tasks for a meeting (idempotent on retry)."""
        now = _utc_now_iso()
        with self.connect() as conn:
            valid_seg_rows = conn.execute(
                "SELECT segment_id FROM transcript_segments WHERE meeting_id = ?",
                (meeting_id,),
            ).fetchall()
            valid_seg_ids = {r["segment_id"] for r in valid_seg_rows}

            conn.execute("DELETE FROM tasks WHERE meeting_id = ?", (meeting_id,))
            for t in tasks:
                seg_id = (
                    t.source_segment_id
                    if t.source_segment_id in valid_seg_ids
                    else None
                )
                assignee = t.assignee.strip() if t.assignee else None
                due = t.due_date.strip() if t.due_date else None
                conn.execute(
                    """
                    INSERT INTO tasks (
                        meeting_id, source_segment_id, description,
                        assignee, due_date, status, created_at
                    ) VALUES (?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        meeting_id,
                        seg_id,
                        t.description.strip(),
                        assignee or None,
                        due or None,
                        now,
                    ),
                )

    def list_tasks(
        self,
        assignee: Optional[str] = None,
        status: Optional[str] = None,
        date_range: Optional[str | dict[str, str]] = None,
    ) -> list[dict[str, Any]]:
        """Query tasks joined with source meeting and exact source transcript segment."""
        sql = """
            SELECT
                t.id,
                t.meeting_id,
                t.source_segment_id,
                t.description,
                t.assignee,
                t.due_date,
                t.status,
                t.created_at,
                m.title AS meeting_title,
                m.meeting_date,
                s.speaker_label AS assigned_by_speaker,
                s.start_sec AS source_start_sec,
                s.end_sec AS source_end_sec,
                s.text AS source_text
            FROM tasks t
            JOIN meetings m ON m.id = t.meeting_id
            LEFT JOIN transcript_segments s ON s.segment_id = t.source_segment_id
            WHERE 1=1
        """
        params: list[Any] = []

        if status and status.lower() != "all":
            sql += " AND LOWER(t.status) = ?"
            params.append(status.lower())

        if assignee:
            sql += " AND LOWER(COALESCE(t.assignee, '')) LIKE ?"
            params.append(f"%{assignee.strip().lower()}%")

        start_d, end_d, special = _parse_date_range(date_range)
        today_str = date.today().isoformat()
        if special == "overdue":
            sql += " AND t.due_date IS NOT NULL AND t.due_date < ? AND t.status = 'pending'"
            params.append(today_str)
        elif special == "upcoming":
            sql += " AND t.due_date IS NOT NULL AND t.due_date >= ? AND t.status = 'pending'"
            params.append(today_str)
        elif special == "no_deadline":
            sql += " AND (t.due_date IS NULL OR t.due_date = '')"
        else:
            if start_d:
                sql += " AND t.due_date IS NOT NULL AND t.due_date >= ?"
                params.append(start_d)
            if end_d:
                sql += " AND t.due_date IS NOT NULL AND t.due_date <= ?"
                params.append(end_d)

        sql += """
            ORDER BY
                CASE WHEN t.status = 'pending' THEN 0 ELSE 1 END,
                CASE WHEN t.due_date IS NULL OR t.due_date = '' THEN 1 ELSE 0 END,
                t.due_date ASC,
                t.id ASC
        """

        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()

        results = []
        for r in rows:
            d = dict(r)
            if d.get("source_start_sec") is not None:
                d["source_timestamp"] = format_timestamp(d["source_start_sec"])
            else:
                d["source_timestamp"] = None
            results.append(d)
        return results

    def update_task(
        self,
        task_id: int,
        assignee: Optional[str] = None,
        due_date: Optional[str] = None,
        status: Optional[str] = None,
        clear_assignee: bool = False,
        clear_due_date: bool = False,
    ) -> None:
        updates: list[str] = []
        params: list[Any] = []
        if clear_assignee:
            updates.append("assignee = NULL")
        elif assignee is not None:
            clean = assignee.strip()
            updates.append("assignee = ?")
            params.append(clean if clean else None)

        if clear_due_date:
            updates.append("due_date = NULL")
        elif due_date is not None:
            clean_due = due_date.strip()
            updates.append("due_date = ?")
            params.append(clean_due if clean_due else None)

        if status is not None:
            updates.append("status = ?")
            params.append(status)

        if not updates:
            return
        params.append(task_id)
        with self.connect() as conn:
            conn.execute(
                f"UPDATE tasks SET {', '.join(updates)} WHERE id = ?",
                params,
            )

    # ------------------------------------------------------------------
    # Events
    # ------------------------------------------------------------------
    def add_event(
        self,
        title: str,
        event_date: str,
        event_time: str = "",
        notes: str = "",
        meeting_id: Optional[str] = None,
    ) -> int:
        now = _utc_now_iso()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO events (title, event_date, event_time, notes, meeting_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (title.strip(), event_date.strip(), event_time.strip(), notes.strip(), meeting_id, now),
            )
            return int(cur.lastrowid)

    def list_events(
        self, date_range: Optional[str | dict[str, str]] = None
    ) -> list[dict[str, Any]]:
        sql = "SELECT * FROM events WHERE 1=1"
        params: list[Any] = []
        start_d, end_d, special = _parse_date_range(date_range)
        today_str = date.today().isoformat()
        if special == "upcoming":
            sql += " AND event_date >= ?"
            params.append(today_str)
        else:
            if start_d:
                sql += " AND event_date >= ?"
                params.append(start_d)
            if end_d:
                sql += " AND event_date <= ?"
                params.append(end_d)
        sql += " ORDER BY event_date ASC, event_time ASC, id ASC"
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]


def _parse_date_range(
    date_range: Optional[str | dict[str, str]],
) -> tuple[Optional[str], Optional[str], Optional[str]]:
    if not date_range:
        return None, None, None
    if isinstance(date_range, dict):
        return date_range.get("start"), date_range.get("end"), None

    val = str(date_range).strip().lower()
    today = date.today()
    if val in {"overdue", "upcoming", "no_deadline"}:
        return None, None, val
    if val == "today":
        iso = today.isoformat()
        return iso, iso, None
    if val == "this_week":
        end = (today + timedelta(days=7)).isoformat()
        return today.isoformat(), end, None
    if ".." in val:
        parts = val.split("..", 1)
        return parts[0].strip() or None, parts[1].strip() or None, None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", val):
        return val, val, None
    return None, None, None
