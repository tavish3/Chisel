<p align="center">
  <img src="frontend/public/Chisel.png" alt="Chisel logo" width="72" />
</p>

<h1 align="center">Chisel</h1>

<p align="center">
  <strong>AI-powered mock interview studio for calibrated practice, live voice or text rounds, evidence-backed diagnostics, and longitudinal analytics.</strong>
</p>

---

## Overview

**Chisel** is a fully containerized, English-only self-interview application built with FastAPI, LangGraph, PostgreSQL, and React. It lets candidates configure realistic technical, behavioral, case study, and HR/culture rounds against their uploaded resume, a job description, a custom brief, or six curated presets—then delivers transparent rubric grading, verbatim transcript evidence, rewrites in the candidate's own voice, synced audio playback, targeted retakes, and readiness tracking over time.

All application services run locally via Docker Compose, with persistent storage for PostgreSQL data, uploaded resumes, and recorded voice clips.

---

## Features

### Setup & Calibration
- **Voice or Text Mode** — Choose Voice Mode or Text Mode per session (locked once started).
- **Flexible Context Input** — Start from any combination of a curated preset, focus topic, pasted job description, custom interview brief, or uploaded `.pdf`/`.docx` resume.
- **6 Curated Presets** — *Node.js & Backend Engineering*, *Full-Stack React & Python*, *System Design & Architecture*, *FAANG Behavioral (Leadership Principles)*, *Product & Strategy Case Study*, and *HR & Culture Fit Screen*.
- **Resume Parsing & JD Gap Analysis** — Extracts structure from `.pdf` (layout-aware multimodal parsing) and `.docx` resumes, auto-detects experience level, and cross-references your skills and projects against the job description to surface matched skills, missing skills, projects worth probing, and custom transcription vocabulary.
- **Seniority & Stretch-Role Coaching** — Configure your current level (`fresher`, `junior`, `mid`, `senior`, `lead`, `career_switcher`) separately from the target role level (`intern`, `junior`, `mid`, `senior`, `lead`). When targeting a higher level, grading stays anchored to the target bar while coaching focuses on bridging the gap.
- **Round Modes, Personas & Company Styles** —
  - 4 standalone round modes with dedicated 5-pillar rubrics: `behavioral`, `technical`, `case_study`, and `hr_culture`.
  - 4 interviewer personas: *Peer*, *Hiring Manager*, *Startup Founder*, and *Bar Raiser*.
  - 5 company/culture styles: *Standard*, *Big Tech*, *Startup*, *Consulting*, and *Enterprise*.
- **Exam Mode vs. Coach Mode** — Exam Mode applies strict grading with no hints and feeds Role Readiness scoring. Coach Mode adds brief per-turn feedback and a **Hint / Nudge** button, tracked separately from Exam analytics.
- **Length, Warm-Up & Adaptive Controls** — `10m Sprint` (3 questions), `30m Standard` (6 questions), or `45m Full` (9 questions), an optional unscored introduction warm-up, and adaptive vs. fixed difficulty (`1–5`).
- **Voice-Only Timing Controls** — Optional answer time limits (`Untimed`, `60s`, `90s`, `120s`, `180s`) and a configurable think-time silence buffer (`5–10s`, default `6s`).

### Live Interview Room
- **Stateful Turn Orchestration** — Powered by a checkpointed LangGraph workflow (`live_interview_graph`) with a dedicated pause step (`interrupt()`) so pausing, resuming, and recovering from dropped requests never re-run the LLM or duplicate turns.
- **Dynamic Probing & Clarifying Questions** — Up to 2 follow-up probes and 2 candidate clarifying questions per core question (enforced deterministically in backend code). Thoughtful clarifying questions are recorded and rewarded during grading.
- **Adaptive Difficulty** — Dynamically raises or lowers the difficulty of upcoming core questions around the same competency based on how you're doing.
- **Voice Pipeline & Turn Detection** — Client-side Silero VAD (`@ricky0123/vad-web` + `onnxruntime-web`), `MediaRecorder` capture, server-side `ffmpeg` normalization to seekable WebM/Opus files on disk, two-step `gemini-transcribe-1` speech-to-text (fast vocabulary-biased transcription live, followed by word-timestamped transcription after the session), and complete (non-streaming) 24 kHz mono WAV playback from Rime Mist v3.
- **Acoustic Ring, Captions & Controls** — Breathing/reactive SVG acoustic ring, hidden-by-default captions toggle (turned on automatically if voice synthesis fails), client-side **Repeat** (replays the last in-memory audio clip with zero extra API calls), **Rephrase**, a 30-second wrap-up nudge, a grace buffer on timeout (waits for your next brief pause, hard-capped at `+8s`), and clear fallback messaging if microphone access is denied.
- **Shareable Scratchpad** — Slide-out CodeMirror 6 editor for pseudo-code, SQL, system outlines, or metric trees. Contents are only sent to the interviewer when **Share with Interviewer** is turned on.
- **Pause, Resume, Early Exit & Closing Phase** — Safe pausing (freezes the timer and discards any unsubmitted voice buffer), early exit (skips grading and scores if no core questions were answered), and a "Questions for Us?" closing phase supporting up to 2 candidate questions.

### Post-Interview Diagnostics & Audio Replay
- **Parallel Diagnostic Pipeline** — After a session ends, `post_interview_graph` runs in the background: for Voice Mode it first generates exact word-by-word transcripts with timestamps using `gemini-transcribe-1`, then runs 4 specialist LLM steps in parallel (rubric grading, own-voice rewrites, transcript annotations, and red flag detection) capped at 2 concurrent calls via `asyncio.Semaphore(2)` to avoid rate-limit spikes, followed by checklist synthesis and optional retake comparison. Progress streams live over SSE with replay on reconnect and keepalive heartbeats.
- **Transparent Rubric & Grade Scale** — 5 round-specific pillars scored `0.0–10.0`, converted deterministically to `0–100` and letter grades (`A+` through `F`), plus a grade for your closing questions.
- **Evidence-Backed Critique & Own-Voice Rewrites** — Each evaluated core question includes a verified quote from your transcript (automatically snapped to the closest exact excerpt if the model slightly paraphrases), *What's Good*, *What's Missing*, *How to Improve*, timeout diagnosis when applicable, and a toggleable **Rewrite in Your Words** built from your actual examples rather than generic textbook prose.
- **Synced Annotated Transcript & Waveform Player** — Color-coded highlights (`strong`, `vague`, `missed`, `neutral`) with diagnostic notes. In Voice Mode, each highlight is automatically aligned to word timestamps so clicking any phrase jumps straight to that moment in `wavesurfer.js` (served via HTTP byte-range `206` responses).
- **Voice Delivery Metrics** — Measured across core answers only: speaking pace (WPM), filler counts and rate (with context rules so words like *"like"* and *"actually"* are only counted when used as fillers—at turn boundaries, next to a pause, or next to punctuation), long silences (`> 2.5s`), and rambling/timed-out flags.
- **Red Flag Detector** — Flags `badmouthing_employer`, `no_ownership`, `dodged_question`, `missing_metrics`, and `overclaiming` with severity (`warning` or `critical`) and supporting transcript quotes.
- **Stuck Evaluation Recovery** — Any session stuck in `evaluating` for more than 5 minutes is marked `failed` on backend startup and shows a **Retry Evaluation** button without losing your transcript.

### Retakes & Across-Session Growth
- **3 Retake Modes (with Comparative Judging)** — Every retake is compared directly against its parent session, reporting overall and per-pillar score deltas, verified improvements, remaining gaps, and an overall verdict.
  - **Polish Retake** — Replays the exact core questions from the parent session at fixed difficulty.
  - **Transfer Retake** — Keeps the same role, round, and persona with fresh questions that avoid repeating the parent's prompts.
  - **Micro-Drill** — Focused 1–2 question session seeded with your prior gap notes (excluded from main Trends and Readiness scoring so short drills don't skew full-mock averages). Offers **Drill Again** if any drilled question scores under `8.0`.
- **Personal Story Bank** — Full CRUD for STAR anecdotes tagged by behavioral theme and question archetype, plus 1-click **Save to Story Bank** from any archived candidate turn with automatic STAR extraction.
- **Progress Trends & Role Readiness** — Separate **Exam** and **Coach** Recharts views (Overall Score, Pillar Score Averages when a specific round type is selected, WPM, and Fillers/min), an Exam-only Role Readiness Score (`60%` last 3 + `40%` all-time average) with a trend direction badge, and a deduplicated interactive **Role Study Checklist**.
- **Filterable Session Archive** — Filter by role, round type, modality, eval mode, status, and date range, with pagination, report drill-down, Polish/Transfer retake triggers (Micro-Drill launches from the report), and full cascade deletion (DB rows, audio files on disk, and LangGraph checkpoint thread).

---

## Demo Account

On container boot, `backend/app/db/seed_demo.py` idempotently seeds a ready-to-explore account:

| Field | Value |
| :--- | :--- |
| **Email** | `demo@chisel.com` |
| **Password** | `demo1234` |
| **Display Name** | `Demo Studio` |

### What Comes Pre-Seeded
- **4 completed sessions** (3 Exam, 1 Coach) across Technical, Behavioral, and Case Study rounds:
  - *Backend Engineer — Technical* (Voice Mode, Exam)
  - *Backend Engineer — Technical (Polish Retake)* (Voice Mode, Exam — includes a retake comparison showing score, pace, and filler-word improvements)
  - *Software Engineer — Behavioral* (Text Mode, Exam)
  - *Product Manager — Case Study* (Text Mode, Coach)
- **Seekable `.webm` audio clips** (with cue indexes and matching word timestamps) so `wavesurfer.js` click-to-seek works out of the box.
- **3 STAR stories** in the Personal Story Bank.
- **5 study checklist items** tied to the seeded roles.

> **Note:** This is a standard user account with no special auth flags or separate endpoint—sign in with these credentials in the regular **Sign In** form on `/login`.

---

## Tech Stack & External Services

### External Services
| Service | Purpose | Configuration |
| :--- | :--- | :--- |
| **Google Gemini API** (AI Studio) | Core LLM (`gemini-3.5-flash-lite`) with explicit per-stage `thinking_level` (`minimal`, `low`, `medium`, `high`) and **no model fallbacks**; Speech-to-Text (`gemini-transcribe-1`, `v1beta` Interactions API) for live transcription and post-interview word timestamps | `GEMINI_API_KEY` |
| **Rime Mist v3 HTTP API** | Sole Text-to-Speech provider (`POST https://mist.api.rime.ai/`), returning complete 24 kHz mono `audio/wav` with 4 persona voices (`blossom`, `gulch`, `ironwood`, `falcon`; fallback `luna`), automatic `<= 950`-char chunking + WAV stitching, and **no secondary TTS fallback** (switches to captions on error) | `RIME_API_KEY`, `RIME_TTS_URL` |
| **LangSmith** *(optional)* | Trace observability for LangChain/LangGraph workflows | `LANGSMITH_TRACING`, `LANGSMITH_API_KEY`, `LANGSMITH_PROJECT` |

### Application Stack
| Layer | Technologies |
| :--- | :--- |
| **Backend** | Python 3.12, `uv`, FastAPI, Pydantic v2, SQLAlchemy 2 (async) + `asyncpg`, Alembic, `sse-starlette`, `PyJWT` + `pwdlib[argon2]`, `python-docx`, `httpx`, `ffmpeg` / `ffprobe`, single-worker Uvicorn |
| **AI Orchestration** | LangChain, `langchain-google-genai>=4.6.0`, `google-genai>=3.8.0`, LangGraph (`>=1.3.3`), `AsyncPostgresSaver` (`langgraph-checkpoint-postgres>=3.3.0`, `psycopg[binary]`, `psycopg-pool`) |
| **Database** | PostgreSQL 16 (`pgvector/pgvector:pg16`) |
| **Frontend** | React 19, TypeScript, Vite 8, React Router v7, TanStack Query v5, Zustand, Tailwind CSS v4, self-hosted `@fontsource` fonts (*Instrument Serif*, *Plus Jakarta Sans*, *JetBrains Mono*) |
| **Audio & Visualization** | Silero VAD (`@ricky0123/vad-web`, `onnxruntime-web`, `vite-plugin-static-copy` under COOP/COEP), `MediaRecorder`, `wavesurfer.js` v7 (`MediaElement` backend), Recharts, CodeMirror 6 (`@uiw/react-codemirror`) |
| **Infrastructure** | Docker & Docker Compose (`postgres`, `backend`, `frontend`) |
| **Testing & Linting** | `ruff`, `pytest`, `pytest-asyncio`, `httpx`, `vitest`, `@testing-library/react`, `playwright` |

---

## Architecture Overview

```text
Browser (http://localhost:5173)
  │  React 19 + Vite (COOP/COEP headers for Silero VAD WASM, /api proxy with no SSE timeout)
  ▼
FastAPI Backend (single-worker Uvicorn, :8000)
  ├── REST + SSE API (/api/*, HttpOnly JWT cookie auth + optional Bearer token for tests)
  ├── live_interview_graph (LangGraph + AsyncPostgresSaver checkpointing)
  ├── post_interview_graph (BackgroundTasks: word-level STT -> 4 parallel specialists -> synthesis)
  ├── External APIs: Gemini API (Core LLM + STT) & Rime Mist v3 (TTS)
  └── LocalStorageProvider (/app/data <- ./storage bind mount, ffmpeg/ffprobe, Range 206 audio)
  │
  ▼
PostgreSQL 16 (pgvector/pgvector:pg16, :5432, pg_data volume)
```

- **Backend entrypoint (`backend/entrypoint.sh`)** waits for PostgreSQL, runs `alembic upgrade head`, runs `seed_demo.py` idempotently, and starts Uvicorn as a single worker (so in-memory evaluation progress buffers and per-session turn locks stay consistent).
- **Persistence:** Database records live in the `pg_data` Docker volume; uploaded resumes and `.webm` recordings live in `./storage` on the host.

---

## Local Setup Guide

### Prerequisites
- **Docker** and **Docker Compose** (v2+)
- **Google AI Studio API Key** — Generate `GEMINI_API_KEY` directly in [Google AI Studio](https://aistudio.google.com/) (required for Core LLM and Speech-to-Text).
- **Rime API Key** — Obtain `RIME_API_KEY` from Rime ([Mist v3 HTTP docs](https://docs.rime.ai/api-reference/mistv3/http)) for Voice Mode Text-to-Speech. *(Optional if you only plan to use Text Mode; if unset in Voice Mode, synthesis fails fast and automatically enables captions.)*
- **Node.js 22+** *(optional)* — Only required if you want to run Playwright E2E tests directly from the host.

### Step-by-Step Setup

#### 1. Clone the repository
```bash
git clone https://github.com/tavish3/Chisel.git
cd Chisel
```

#### 2. Create your environment file
Copy `.env.example` to `.env`:

**macOS / Linux / Git Bash:**
```bash
cp .env.example .env
```

**Windows PowerShell:**
```powershell
Copy-Item .env.example .env
```

Edit `.env` and fill in your API keys and a strong random `JWT_SECRET_KEY`:

```env
GEMINI_API_KEY=your_gemini_api_key_here
RIME_API_KEY=your_rime_api_key_here
RIME_TTS_URL=https://mist.api.rime.ai/
JWT_SECRET_KEY=replace_with_a_long_random_secret_string
```

*(You can keep the default local PostgreSQL settings as-is unless port `5432` conflicts with an existing service on your machine.)*

#### 3. Build and start the stack
```bash
docker compose up --build -d
```

On first startup, the stack will:
1. Start `postgres` (`pgvector/pgvector:pg16`) and wait until healthy.
2. Build `backend` (Python 3.12, `uv`, `ffmpeg`), run Alembic migrations, seed the demo account and assets, and start FastAPI on port `8000`.
3. Build and start the Vite frontend dev server on port `5173`.

Check container health:
```bash
docker compose ps
curl http://localhost:8000/api/health
```
Expected health response:
```json
{"status":"ok","db":"connected"}
```

#### 4. Open Chisel
Navigate to:
- **App:** [http://localhost:5173](http://localhost:5173)
- **Backend OpenAPI Docs:** [http://localhost:8000/docs](http://localhost:8000/docs)

> **Important (Voice Mode Microphone Access):** Always open the app at **`http://localhost:5173`** (not `127.0.0.1` or a LAN IP). Browsers require a secure context (`localhost` or HTTPS) for `getUserMedia` and `AudioWorklet` / Silero VAD.

Sign in with the demo account (`demo@chisel.com` / `demo1234`) or register a new account from the **Create Account** tab.

#### 5. Stopping or resetting
- **Stop containers (preserves database and `./storage` files):**
  ```bash
  docker compose down
  ```
- **View logs:**
  ```bash
  docker compose logs -f backend frontend
  ```
- **Full clean reset (wipes database volume):**
  ```bash
  docker compose down -v
  ```
  *(To also remove locally stored resumes and recorded turn audio, delete the contents of `./storage/`.)*

---

## Environment Variables Reference

| Variable | Required | Default | Description |
| :--- | :---: | :--- | :--- |
| `GEMINI_API_KEY` | Yes | — | Google AI Studio API key for `gemini-3.5-flash-lite` and `gemini-transcribe-1` |
| `RIME_API_KEY` | Voice TTS | `""` | Rime API key for Mist v3 TTS (missing key triggers caption fallback in Voice Mode) |
| `RIME_TTS_URL` | No | `https://mist.api.rime.ai/` | Rime Mist v3 HTTP endpoint |
| `POSTGRES_USER` | Yes | `interviewer` | PostgreSQL user |
| `POSTGRES_PASSWORD` | Yes | `interviewer_local_pass` | PostgreSQL password |
| `POSTGRES_DB` | Yes | `interviewer_db` | PostgreSQL database name |
| `DATABASE_URL` | Yes | `postgresql+asyncpg://...` | SQLAlchemy async connection URL |
| `CHECKPOINTER_DB_URL` | Yes | `postgresql://...` | Psycopg connection URL for LangGraph `AsyncPostgresSaver` |
| `LANGGRAPH_STRICT_MSGPACK` | No | `true` | Restricts LangGraph checkpoint serialization to strict JSON-safe primitives/dicts |
| `JWT_SECRET_KEY` | Yes | — | Signing secret for `HttpOnly` JWT auth cookies (replace the placeholder in `.env.example`) |
| `JWT_EXPIRE_HOURS` | No | `24` | JWT expiration lifetime in hours |
| `STORAGE_DIR` | No | `/app/data` | Container path bind-mounted to `./storage` |
| `LANGSMITH_TRACING` | No | `false` | Enable optional LangSmith tracing |
| `LANGSMITH_API_KEY` | No | `""` | LangSmith API key (used when `LANGSMITH_TRACING=true`) |
| `LANGSMITH_PROJECT` | No | `ai-self-interviewer` | LangSmith project name |

---

## Verification & Testing

Run backend lint/tests and frontend build/unit tests inside the running containers:

```bash
# Backend lint & test suite
docker compose exec backend ruff check .
docker compose exec backend pytest -q

# Frontend type-check, build & Vitest suite
docker compose exec frontend npm run build
docker compose exec frontend npx vitest run
```

To run the **Playwright E2E suite** from the host (with the stack running and valid `GEMINI_API_KEY` configured):

```bash
cd frontend
npm ci
npx playwright install chromium
npx playwright test
```

> **Note:** The first E2E test invokes live Gemini planning and grading against `http://localhost:5173` (configured with a 240s timeout). The second test verifies seeded demo audio playback/seeking in `wavesurfer.js`, Trends, and Story Bank.

---

## Project Structure

```text
.
├── compose.yaml                              # 3-container local stack (postgres, backend, frontend)
├── .env.example                              # Environment variable template
├── storage/                                  # Persisted resumes & seekable .webm clips (created at runtime; gitignored)
├── backend/
│   ├── Dockerfile                            # Python 3.12 + uv + ffmpeg
│   ├── entrypoint.sh                         # DB wait, Alembic migrate, demo seed, single-worker Uvicorn
│   ├── pyproject.toml                        # Dependencies & pytest/ruff config
│   ├── alembic/                              # Database migrations (0001_initial_schema, 0002_remove_is_demo)
│   ├── app/
│   │   ├── main.py                           # FastAPI app, lifespan (checkpointer, TTS client, orphan recovery)
│   │   ├── api/                              # REST & SSE routes (health, auth, presets, resumes, sessions, audio, analytics, stories, checklist)
│   │   ├── core/                             # Config, JWT security, SSE event bus, LocalStorageProvider
│   │   ├── db/                               # Async SQLAlchemy engine, ORM models, idempotent seed_demo.py
│   │   ├── graphs/
│   │   │   ├── live_interview/               # Stateful turn graph with dedicated pause (interrupt()) node
│   │   │   └── post_interview/               # Parallel diagnostic fan-out & synthesis graph
│   │   ├── schemas/                          # Pydantic v2 API & structured LLM schemas
│   │   └── services/                         # gemini_client, stt_service, tts_service, document_parser, delivery_metrics, presets
│   └── tests/                                # 11 pytest modules covering API, graphs, audio, analytics & resilience
└── frontend/
    ├── Dockerfile                            # Node 22 dev server
    ├── vite.config.ts                        # /api proxy, COOP/COEP headers, static copy of Silero VAD & ONNX WASM
    ├── public/Chisel.png                     # Brand logo & favicon
    ├── e2e/chisel.e2e.ts                     # Playwright E2E suite
    └── src/
        ├── App.tsx                           # Router & auth guard
        ├── components/                       # BrandMark, TopNav, AcousticRing, SyncedWaveformPlayer, Scratchpad, UI primitives
        ├── lib/                              # API client + SSE parser, audio/VAD/recorder helpers, types
        ├── pages/                            # Login, Home, Setup, InterviewRoom, Report, History, Trends, StoryBank
        └── stores/interviewStore.ts          # Zustand live room & voice timer state machine
```

---

## Troubleshooting & Notes

- **No microphone / VAD error in Voice Mode:** Confirm you are visiting `http://localhost:5173`, microphone permissions are allowed in the browser, and no browser extension is blocking `Cross-Origin-Embedder-Policy: require-corp` resources under `/libs/`.
- **TTS falls back to captions automatically:** Check that `RIME_API_KEY` is set in `.env` and valid. On `429`, `5xx`, or timeouts, Chisel retries 3 times with jittered backoff before switching to captions (`tts_fallback`); if the key is missing or Rime returns another `4xx` error, it falls back to captions immediately.
- **No TTS audio caching:** By design, interviewer audio is synthesized live and kept only in browser memory, so **Repeat** is disabled after a page reload or Resume until the next prompt arrives.
- **Gemini `403` / free-tier errors:** Make sure `GEMINI_API_KEY` was created directly inside Google AI Studio.
- **Single-worker backend requirement:** Keep Uvicorn running as a single worker (`--workers` is intentionally omitted) because in-memory evaluation progress buffers and per-session turn locks live in process memory.

---

## License

This project is provided strictly **for demonstration purposes** only.
