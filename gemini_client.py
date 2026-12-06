"""Official Google Gen AI SDK wrapper for transcription, extraction, embeddings, chat, and TTS."""

from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any, Callable, Optional

from google import genai

from config import Settings
from db import format_timestamp
from models import MeetingExtraction, TranscriptTurn, WordToken


def parse_offset_seconds(offset: Optional[str | float | int]) -> float:
    """Parse Gemini duration offset strings like '1.25s', '500ms', or '01:23' into seconds."""
    if offset is None:
        return 0.0
    if isinstance(offset, (int, float)):
        return float(offset)
    s = str(offset).strip().lower()
    if not s:
        return 0.0
    if s.endswith("ms"):
        try:
            return float(s[:-2]) / 1000.0
        except ValueError:
            return 0.0
    if s.endswith("s"):
        try:
            return float(s[:-1])
        except ValueError:
            return 0.0
    if ":" in s:
        parts = s.split(":")
        try:
            nums = [float(p) for p in parts]
            if len(nums) == 2:
                return nums[0] * 60 + nums[1]
            if len(nums) == 3:
                return nums[0] * 3600 + nums[1] * 60 + nums[2]
        except ValueError:
            return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def normalize_speaker_label(raw: Optional[str]) -> str:
    """Convert raw diarization labels like 'spk_0' or 'spk:0' into 'Speaker 0'."""
    if not raw:
        return "Speaker 0"
    cleaned = raw.strip()
    m = re.fullmatch(r"spk[:_\s-]*(\d+)", cleaned, flags=re.IGNORECASE)
    if m:
        return f"Speaker {m.group(1)}"
    return cleaned


class GeminiClient:
    """Thin wrapper around the official google-genai SDK."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        if not settings.gemini_api_key:
            raise ValueError("GEMINI_API_KEY is not configured.")
        self._client = genai.Client(
            api_key=settings.gemini_api_key,
            http_options={"api_version": "v1beta"},
        )

    def transcribe_audio(self, audio_path: Path | str) -> list[WordToken]:
        """Transcribe audio with speaker diarization and word-level timestamps."""
        audio_file = self._client.files.upload(file=str(audio_path))
        response = self._client.interactions.create(
            model=self.settings.transcribe_model,
            input=[
                {
                    "type": "audio",
                    "uri": audio_file.uri,
                    "mime_type": audio_file.mime_type or "audio/wav",
                }
            ],
            generation_config={
                "transcription_config": {
                    "mode": {
                        "type": "verbatim",
                        "diarization_mode": "speaker",
                        "timestamp_granularities": ["word"],
                    }
                }
            },
        )
        return self._extract_word_tokens(response)

    @staticmethod
    def _extract_word_tokens(response: Any) -> list[WordToken]:
        words: list[WordToken] = []
        steps = getattr(response, "steps", None) or []
        for step in steps:
            if getattr(step, "type", None) != "model_output":
                continue
            for part in getattr(step, "content", None) or []:
                if getattr(part, "type", None) != "text":
                    continue
                for ann in getattr(part, "annotations", None) or []:
                    if getattr(ann, "type", None) == "word_info":
                        text = (getattr(ann, "text", None) or "").strip()
                        if not text:
                            continue
                        words.append(
                            WordToken(
                                text=text,
                                start_sec=parse_offset_seconds(getattr(ann, "start_offset", None)),
                                end_sec=parse_offset_seconds(getattr(ann, "end_offset", None)),
                                speaker=normalize_speaker_label(getattr(ann, "speaker", None)),
                            )
                        )
        if not words:
            fallback_text = (getattr(response, "output_text", None) or "").strip()
            if fallback_text:
                words.append(
                    WordToken(
                        text=fallback_text,
                        start_sec=0.0,
                        end_sec=0.0,
                        speaker="Speaker 0",
                    )
                )
        return words

    def extract_meeting_insights(
        self,
        turns: list[TranscriptTurn],
        meeting_title: str,
        meeting_date: str,
    ) -> MeetingExtraction:
        """Extract summary, key decisions, and tasks validated with Pydantic."""
        transcript_lines = [
            f"[{t.segment_id}] ({format_timestamp(t.start_sec)}) {t.speaker_label}: {t.text}"
            for t in turns
        ]
        transcript_block = "\n".join(transcript_lines)

        prompt = f"""You are analyzing a meeting transcript.
Meeting Title: {meeting_title}
Meeting Date: {meeting_date}

Transcript (each line has [segment_id], timestamp, speaker, and text):
{transcript_block}

Extract:
1. A concise 2-4 sentence summary.
2. Concrete key decisions made in the meeting.
3. Explicitly assigned action items (tasks).
   - Set `source_segment_id` to the exact `[segment_id]` where the task was assigned.
   - `assignee` can be a different person from the speaker (for example, if Speaker 0 assigns a task to Rahul, `assignee` is "Rahul" while `source_segment_id` is Speaker 0's segment).
   - If the assignee is unknown or not stated, set `assignee` to null.
   - If the due date is missing or ambiguous (e.g., "soon", "later"), set `due_date` to null. Only output `YYYY-MM-DD` when a specific date or unambiguous relative day (e.g., "this Friday" relative to {meeting_date}) is stated.
"""

        interaction = self._client.interactions.create(
            model=self.settings.llm_model,
            input=prompt,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": MeetingExtraction.model_json_schema(),
            },
        )
        return MeetingExtraction.model_validate_json(interaction.output_text)

    def embed_text(self, text: str) -> list[float]:
        """Generate a single embedding vector using gemini-embedding-2."""
        result = self._client.models.embed_content(
            model=self.settings.embed_model,
            contents=text,
        )
        return list(result.embeddings[0].values)

    def chat_with_tools(
        self,
        prompt: str,
        tools: list[dict[str, Any]],
        tool_executor: Callable[[str, dict[str, Any]], Any],
        max_turns: int = 6,
        on_event: Optional[Callable[[dict[str, Any]], None]] = None,
    ) -> str:
        """Run a tool-calling interaction loop and return the final text answer."""
        if on_event:
            on_event({"type": "step", "label": "Understanding question & planning database queries..."})

        interaction = self._client.interactions.create(
            model=self.settings.llm_model,
            input=prompt,
            tools=tools,
        )

        for _ in range(max_turns):
            fc_steps = [
                step
                for step in (getattr(interaction, "steps", None) or [])
                if getattr(step, "type", None) == "function_call"
            ]
            if not fc_steps:
                break

            function_results = []
            for fc in fc_steps:
                args = getattr(fc, "arguments", None) or {}
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except json.JSONDecodeError:
                        args = {}
                result = tool_executor(fc.name, args)
                function_results.append(
                    {
                        "type": "function_result",
                        "name": fc.name,
                        "call_id": fc.id,
                        "result": [{"type": "text", "text": json.dumps(result, default=str)}],
                    }
                )

            if on_event:
                on_event({"type": "step", "label": "Synthesizing grounded answer & verifying citations..."})

            interaction = self._client.interactions.create(
                model=self.settings.llm_model,
                input=function_results,
                tools=tools,
                previous_interaction_id=interaction.id,
            )

        return (getattr(interaction, "output_text", None) or "").strip()

    def synthesize_speech(self, text: str, voice: str = "Kore") -> bytes:
        """Convert answer text into WAV audio bytes using Gemini TTS."""
        interaction = self._client.interactions.create(
            model=self.settings.tts_model,
            input=[
                {
                    "type": "user_input",
                    "content": [
                        {
                            "type": "text",
                            "text": text,
                            "annotations": [
                                {
                                    "type": "speech_metadata",
                                    "style": "clear, natural, and helpful",
                                }
                            ],
                        }
                    ],
                }
            ],
            response_format={"type": "audio"},
            generation_config={"speech_config": [{"voice": voice}]},
        )
        audio_obj = getattr(interaction, "output_audio", None)
        if not audio_obj or not getattr(audio_obj, "data", None):
            raise RuntimeError("No audio data returned by TTS model.")
        data = audio_obj.data
        if isinstance(data, bytes):
            return data
        return base64.b64decode(data)
