# Meeting Action Tracker

A local-first **Meeting Action Tracker** that records or ingests meeting audio, generates speaker-diarized transcripts with word-level timestamps, extracts structured summaries, key decisions, and action items with Pydantic, indexes transcripts into **SQLite FTS5 + ChromaDB** for **Hybrid RAG**, and provides a real-time **Meeting Assistant** with verified segment citations and on-demand **Text-to-Speech (TTS)** playback.

![Meeting Action Tracker — System Architecture & Tech Stack](docs/architecture.png)

---

## 1. What It Does & End-to-End Flow

1. **Capture or Upload Audio**
   - Record directly in the browser via the **Microphone Studio** (`MediaRecorder` API with live pulse indicator & `MM:SS` timer) or upload an audio file (`.wav`, `.mp3`, `.m4a`, `.ogg`, `.flac`, `.webm`).
   - Validates recording length (**up to 30 minutes** / `1800` seconds) before transcription and stores the original audio locally in `data/recordings/`.
2. **Verbatim Transcription & Speaker Diarization (`gemini-3.5-transcribe`)**
   - Uploads the recording via the Google Gen AI Files API and calls `gemini-3.5-transcribe` with `type="verbatim"`, `diarization_mode="speaker"`, and `timestamp_granularities=["word"]`.
   - Groups consecutive words from the same speaker into timestamped speaker turns (`TranscriptTurn`) with deterministic segment IDs (`<meeting_id>_seg_0000`, etc.).
3. **Structured Extraction (`gemini-3.5-flash-lite` + Pydantic)**
   - Extracts a concise meeting summary, key decisions, and explicitly assigned action items validated against the `MeetingExtraction` Pydantic schema.
   - Assignees can differ from the speaker who spoke (e.g., Speaker 0 assigning a task to Rahul), while `source_segment_id` links each task back to the exact spoken turn and timestamp. Unstated or ambiguous deadlines remain `null` ("No deadline set").
4. **Dual-Index Persistence (SQLite + FTS5 + ChromaDB)**
   - **SQLite** is the single source of truth (`meetings`, `transcript_segments`, `tasks`, `events`).
   - **SQLite FTS5** maintains a full-text keyword index (`transcript_fts`) ranked with `BM25`.
   - **ChromaDB** (`chromadb.PersistentClient` at `data/chroma/`, collection `meeting_transcripts`) stores `gemini-embedding-2` vectors keyed by SQLite `segment_id`.
   - **Failure Isolation & Idempotent Retry**: Re-processing reuses the same `meeting_id` without duplicating tasks or vectors. If ChromaDB indexing fails after SQLite commits, the meeting remains usable (`vector_status="failed"`) and exposes a one-click **Retry indexing** button.
5. **Hybrid RAG & Grounded Assistant (`gemini-3.5-flash-lite` + `gemini-3.8-flash-lite-tts`)**
   - Streams live reasoning and database search steps over Server-Sent Events (`POST /api/chat/stream`) so the user sees what is being queried in real time (`list_tasks`, `search_transcripts`, `list_events`).
   - Renders Markdown answers with clickable citation pills (`meeting title · date · timestamp`) that open the exact meeting, expand the transcript, and scroll to + highlight the cited speaker segment.
   - Per-answer **Listen** button generates WAV audio on demand via `gemini-3.8-flash-lite-tts`.

---

## 2. Architecture & Data Flow

```mermaid
flowchart LR
    UI["Browser UI (HTML/CSS/JS)<br/>Tasks · Meetings · Mic Studio · Chat"]
    API["Starlette + Uvicorn (app.py)<br/>REST API & /api/chat/stream SSE"]
    PIPE["Pipeline (pipeline.py)<br/>30m Validation · Turn Grouping · Retry"]
    RET["Hybrid Retrieval (retrieval.py)<br/>RRF Fusion (FTS5 BM25 + ChromaDB)"]
    CHAT["Assistant (chat.py)<br/>Read-only Tool Calling + Citations"]
    GEM["Google Gen AI SDK (gemini_client.py)<br/>Transcribe · Flash-Lite · Embedding-2 · TTS"]
    SQL["SQLite + FTS5 (db.py)<br/>meetings · transcript_segments · tasks · events"]
    VEC["ChromaDB (data/chroma/)<br/>meeting_transcripts collection"]

    UI <-->|JSON / Multipart / SSE| API
    API --> PIPE
    API --> CHAT
    PIPE --> GEM
    PIPE --> SQL
    PIPE --> VEC
    CHAT --> GEM
    CHAT --> SQL
    CHAT --> RET
    RET --> SQL
    RET --> VEC
    RET --> GEM
```

---

## 3. Tech Stack

| Layer | Technology | Purpose |
| :--- | :--- | :--- |
| **Frontend** | Semantic HTML5, CSS3 (Light Frosted Glassmorphism), Vanilla JS | Viewport-fitted two-column CRM workspace, recording studio, date-range filter, live SSE step timeline, Markdown renderer, and audio playback |
| **Web Server & Streaming** | **Starlette** + **Uvicorn** (`python-multipart`) | Serves static UI, REST endpoints, audio uploads, WAV TTS responses, and SSE streaming (`/api/chat/stream`) |
| **Schema Validation** | **Pydantic v2** | Enforces strict schemas for word tokens, speaker turns, structured task extraction (`MeetingExtraction`), and verified citations |
| **Primary Database & Keyword Search** | **SQLite** + **SQLite FTS5 (`BM25`)** | Authoritative relational storage for meetings, segments, tasks, and events; BM25 keyword search over transcripts |
| **Vector Database** | **ChromaDB** (`PersistentClient`) | Persistent vector store (`data/chroma/`, collection `meeting_transcripts`) keyed by SQLite `segment_id` |
| **Speech-to-Text (ASR)** | `gemini-3.5-transcribe` | Verbatim audio transcription with speaker diarization and word-level timestamps |
| **Reasoning & Extraction** | `gemini-3.5-flash-lite` | Structured JSON extraction (summary, decisions, tasks) and read-only chatbot tool calling |
| **Embeddings** | `gemini-embedding-2` | Semantic embeddings for transcript turns and natural-language queries |
| **Text-to-Speech (TTS)** | `gemini-3.8-flash-lite-tts` | On-demand spoken WAV synthesis for chatbot answers |
| **Testing** | **pytest** + Starlette `TestClient` | End-to-end automated verification (mocked Gemini, SQLite/FTS5/ChromaDB, idempotency, SSE, and HTTP endpoints) |

---

## 4. How Every Component Works & Is Used

### Backend Modules

| File | Key Symbols | Responsibility & How It Works |
| :--- | :--- | :--- |
| [config.py](config.py) | `Settings`, `get_settings()`, `MAX_RECORDING_SECONDS` | Loads `.env` (`load_dotenv(override=False)`), configures `GEMINI_API_KEY`, configurable model IDs, `30`-minute (`1800s`) max duration, and local paths (`data/meeting_tracker.db`, `data/chroma`, `data/recordings`). |
| [models.py](models.py) | `WordToken`, `TranscriptTurn`, `ExtractedTask`, `MeetingExtraction`, `Citation`, `ChatResponse` | Defines all Pydantic data contracts used between transcription, structured LLM extraction, database persistence, and chat responses. |
| [db.py](db.py) | `Database`, `format_timestamp()` | Manages 4 core SQLite tables (`meetings`, `transcript_segments`, `tasks`, `events`) plus the `transcript_fts` FTS5 virtual table. Supports `list_tasks` (joined with `meetings` and `transcript_segments`), `search_fts` (sanitized query + `bm25(transcript_fts)`), `rename_speaker_label` (updates both SQLite and FTS5), `replace_meeting_transcript`, `replace_meeting_tasks`, and `list_events`. |
| [gemini_client.py](gemini_client.py) | `GeminiClient`, `parse_offset_seconds()`, `normalize_speaker_label()` | Official `google-genai` SDK wrapper (`v1beta` Interactions API + `embed_content`). Uploads audio via `client.files.upload`, parses `WordInfo` annotations, runs Pydantic structured JSON extraction, runs multi-turn tool calling with `on_event` step callbacks, generates embeddings, and synthesizes WAV speech. |
| [pipeline.py](pipeline.py) | `process_meeting()`, `index_meeting_vectors()`, `group_words_into_turns()`, `validate_audio_duration()`, `AudioDurationError` | Saves audio to `data/recordings/`, validates duration (`<= 30 min`), groups consecutive same-speaker words into turns (`<meeting_id>_seg_XXXX`), commits SQLite + FTS5 first, then embeds and upserts into ChromaDB. Supports idempotent retries and independent vector re-indexing. |
| [retrieval.py](retrieval.py) | `VectorStore`, `hybrid_search()` | Wraps `chromadb.PersistentClient` (`meeting_transcripts`). `hybrid_search()` runs FTS5 BM25 keyword search + ChromaDB cosine similarity search, merges rankings with Reciprocal Rank Fusion (`1 / (60 + rank)`), deduplicates by `segment_id`, and fetches authoritative text, speaker names, and timestamps from SQLite. |
| [chat.py](chat.py) | `CHAT_TOOLS`, `answer_question()` | Exposes 3 read-only tools (`list_tasks`, `search_transcripts`, `list_events`) to `gemini-3.5-flash-lite`. Emits live `step` / `step_done` events as each database/vector search executes and collects verified `Citation` objects strictly from returned SQLite records. |
| [demo_data.py](demo_data.py) | `load_demo_data()` | Idempotently seeds 5 realistic meetings (`demo_mtg_01`–`demo_mtg_05`), 15 timestamped speaker turns, 11 tasks (2 overdue, due-soon, upcoming, undated, and completed), and 3 upcoming events — works completely offline without an API key. |
| [app.py](app.py) | `app`, REST & SSE routes | Starlette application serving `static/` and exposing `/api/state`, `/api/demo`, `/api/tasks/{id}`, `/api/events`, `/api/meetings/process`, `/api/meetings/{id}/retry-indexing`, `/api/meetings/{id}/rename-speaker`, `/api/chat`, `/api/chat/stream` (SSE), and `/api/tts`. |

### Frontend (`static/`)

| File | Responsibility & Key Features |
| :--- | :--- |
| [static/index.html](static/index.html) | Viewport-fitted (`100vh`) two-column CRM shell: floating glass top bar, 4 KPI cards (**Overdue**, **Upcoming**, **No Deadline**, **Meetings**), tabbed **Task Deadlines & Events**, **Meeting History** with date-range picker, **Meeting Assistant**, and modals for **Record / Upload Meeting**, **Add Event**, and **Edit Task**. |
| [static/styles.css](static/styles.css) | Light-mode frosted glassmorphism (`backdrop-filter: blur(18px) saturate(175%)`), pastel ambient mesh canvas, priority row highlights (`Urgent · Overdue` rose, `Due Today/Soon` amber, `Upcoming` emerald, `Event` violet), curved pill buttons, pulsing recording ring, and animated chat thinking timeline. |
| [static/app.js](static/app.js) | Client-side state management, `MediaRecorder` microphone capture + live timer, `Show more (+N)` section toggles, CRM tab filtering, 10-day default calendar filter (auto-widens on citation click), SSE `/api/chat/stream` consumer, XSS-safe Markdown renderer (`renderMarkdown`), and inline `<audio>` TTS playback. |

---

## 5. Database Schema (SQLite + FTS5 + ChromaDB)

- **`meetings`**: `id`, `title`, `meeting_date`, `audio_path`, `duration_sec`, `summary`, `key_decisions` (JSON), `processing_status`, `vector_status`, `error_message`, `created_at`
- **`transcript_segments`**: `segment_id` (PK), `meeting_id` (FK), `turn_index`, `speaker_label`, `start_sec`, `end_sec`, `text`
- **`tasks`**: `id` (PK), `meeting_id` (FK), `source_segment_id` (FK), `description`, `assignee` (nullable), `due_date` (nullable), `status` (`pending` / `completed`), `created_at`
- **`events`**: `id` (PK), `title`, `event_date`, `event_time`, `notes`, `meeting_id` (FK), `created_at`
- **`transcript_fts`** (`FTS5`): `segment_id UNINDEXED`, `meeting_id UNINDEXED`, `speaker_label`, `text`
- **ChromaDB (`meeting_transcripts`)**: `id = segment_id`, `embedding = gemini-embedding-2(text)`, `document = text`, `metadata = {meeting_id, speaker_label, start_sec, end_sec, meeting_date}`

---

## 6. API Endpoints

| Method & Path | Purpose |
| :--- | :--- |
| `GET /` | Serves the HTML/CSS/JS dashboard ([static/index.html](static/index.html)). |
| `GET /api/state` | Returns `api_configured`, `vector_count`, `tasks`, `events`, `meetings`, and `segments_by_meeting`. |
| `POST /api/demo` | Loads demo data into SQLite/FTS5 (and indexes ChromaDB vectors if `GEMINI_API_KEY` is configured). |
| `PATCH /api/tasks/{task_id}` | Updates task `assignee`, `due_date`, or `status` (`completed`). |
| `POST /api/events` | Creates a manual upcoming event. |
| `POST /api/meetings/process` | Accepts multipart `title`, `meeting_date`, and `audio` (mic or file); runs full pipeline. |
| `POST /api/meetings/{meeting_id}/retry-indexing` | Retries ChromaDB vector indexing from existing SQLite segments without duplicating tasks. |
| `POST /api/meetings/{meeting_id}/rename-speaker` | Renames speaker labels (e.g., `Speaker 0` -> `Priya`) across SQLite and FTS5. |
| `POST /api/chat` | Synchronous JSON chatbot endpoint. |
| `POST /api/chat/stream` | SSE endpoint streaming live `step`, `step_done`, and `final` events with verified citations. |
| `POST /api/tts` | Converts an assistant answer into WAV audio using `gemini-3.8-flash-lite-tts`. |

---

## 7. Windows Setup & Run Instructions

1. Create and activate a virtual environment:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

2. Install dependencies:

```powershell
pip install -r requirements.txt
```

3. Configure environment variables:

```powershell
Copy-Item .env.example .env
```

Edit `.env` and set `GEMINI_API_KEY` (optional if you only want to run the offline demo).

All model IDs are configurable via `.env`:
- `GEMINI_TRANSCRIBE_MODEL=gemini-3.5-transcribe`
- `GEMINI_LLM_MODEL=gemini-3.5-flash-lite`
- `GEMINI_EMBED_MODEL=gemini-embedding-2`
- `GEMINI_TTS_MODEL=gemini-3.8-flash-lite-tts`

4. Run the application:

```powershell
python app.py
```

Open **`http://127.0.0.1:8000`** in your browser.

5. Run automated tests:

```powershell
pytest -v
```

---

## 8. Quick Demo Walkthrough

1. Open `http://127.0.0.1:8000` and click **Load Demo Data** in the top bar (works offline; also generates ChromaDB vectors when `GEMINI_API_KEY` is set).
2. In **Task Deadlines & Events**, inspect the priority-highlighted **Overdue** (`Urgent · Overdue`), **Upcoming Deadlines** (`Due Soon`), **No Deadline Set**, and **Upcoming Events** sections; click **Show more (+N)**, **Edit**, **Done**, or **+ Event**.
3. In **Meeting History**, use the **From / To** calendar date filter (defaults to last 10 days; click **All** for full history), select **Q4 Product & Budget Sync**, and rename `Speaker 0` to `Alex`.
4. (With `GEMINI_API_KEY` set) In **Meeting Assistant**, click **"Pending for Rahul?"** to watch the live database/vector search timeline animate, click a green citation pill to jump to the highlighted transcript segment, and click **Listen** to hear the answer spoken aloud.
5. (With `GEMINI_API_KEY` set) Click **Record / Add Meeting** in the top bar to record from your microphone or upload a recording (<= 30 min) and process it end-to-end.
