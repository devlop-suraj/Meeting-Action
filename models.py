"""Pydantic models for transcription, structured extraction, and chat citations."""

from __future__ import annotations

from typing import Literal, Optional
from pydantic import BaseModel, Field


class WordToken(BaseModel):
    """A single transcribed word with speaker label and audio offsets."""

    text: str
    start_sec: float = 0.0
    end_sec: float = 0.0
    speaker: str = "Speaker 0"


class TranscriptTurn(BaseModel):
    """Consecutive words from one speaker grouped into a timestamped turn."""

    segment_id: str
    meeting_id: str
    turn_index: int
    speaker_label: str
    start_sec: float
    end_sec: float
    text: str


class ExtractedTask(BaseModel):
    """Action item explicitly assigned during the meeting."""

    description: str = Field(description="Clear, concise action item description.")
    assignee: Optional[str] = Field(
        default=None,
        description="Person assigned to do the task, or null if unknown/unassigned.",
    )
    due_date: Optional[str] = Field(
        default=None,
        description="Due date in YYYY-MM-DD format if explicitly stated, otherwise null.",
    )
    source_segment_id: str = Field(
        description="Exact segment_id from the transcript where this task was assigned."
    )


class MeetingExtraction(BaseModel):
    """Structured meeting summary, key decisions, and extracted tasks."""

    summary: str = Field(description="Concise 2-4 sentence summary of the meeting.")
    key_decisions: list[str] = Field(
        default_factory=list,
        description="List of concrete decisions agreed upon in the meeting.",
    )
    tasks: list[ExtractedTask] = Field(
        default_factory=list,
        description="Explicitly assigned action items linked to source_segment_id.",
    )


class Citation(BaseModel):
    """Verified source citation pointing to a real meeting and transcript segment."""

    meeting_id: str
    meeting_title: str
    meeting_date: str
    segment_id: str
    start_sec: float
    timestamp_label: str
    speaker_label: str
    excerpt: str = ""


class ChatResponse(BaseModel):
    """Chatbot response with grounded answer text and verified citations."""

    answer: str
    citations: list[Citation] = Field(default_factory=list)
    used_tools: list[str] = Field(default_factory=list)
    status: Literal["ok", "no_api_key", "error"] = "ok"
