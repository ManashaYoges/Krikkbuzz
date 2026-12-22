# Krikbuzz Live

Real-time cricket match centre with AI commentary, grounded match Q&A, over-based predictions, live leaderboard, and moderated fan chat.

> **Status:** Phase 7 complete (Backend Core, Auth/RBAC, Match Engine with ACID Transactions, Continuous Demo Simulator, Zero-Gap WebSocket Replay, Predictions & Cumulative Leaderboard, Live Chat with Atomic Rate Limiting & AI Moderation, Non-Blocking AI Commentary, Grounded Ask the Match, and Responsive React + Vite Frontend). Phase 8 (final deployment hardening) has not started.

## Stack

- **Frontend:** React + Vite + Tailwind CSS
- **Backend:** Python 3.11 + FastAPI + Motor (MongoDB) + Native WebSockets
- **Auth:** JWT (HS256) + Argon2id password hashing
- **AI:** Google Gemini API (`google-genai`)

## Design Documentation

- [ARCHITECTURE.md](./ARCHITECTURE.md) — System design, security/RBAC, async AI pipeline, environment config
- [DATABASE_SCHEMA.md](./DATABASE_SCHEMA.md) — MongoDB collections, indexes, atomicity guarantees
- [API_CONTRACT.md](./API_CONTRACT.md) — Exact REST endpoints, request/response payloads, error codes
- [WEBSOCKET_DESIGN.md](./WEBSOCKET_DESIGN.md) — Event envelopes, zero-gap replay algorithm, client reconnection
- [IMPLEMENTATION_PLAN.md](./IMPLEMENTATION_PLAN.md) — Phase-by-phase build plan covering M1–M7

## Project Structure

```text
Krikbuzz/
├── backend/                  # FastAPI modular backend (Phase 2–6)
│   ├── app/
│   │   ├── api/routes/       # REST & WebSocket route controllers
│   │   ├── core/             # Config, logging, security, database, seed
│   │   ├── models/           # Pydantic schemas
│   │   ├── repositories/     # MongoDB data access layer
│   │   ├── services/         # Match, simulator, predictions, chat, AI, worker
│   │   └── ws/               # ConnectionManager & replay logic
│   ├── tests/                # Pytest unit & integration tests
│   ├── .env.example
│   └── requirements.txt
├── frontend/                 # React + Vite mobile-first UI (Phase 7)
│   ├── public/
│   ├── src/
│   │   ├── api/              # REST client & endpoint wrappers
│   │   ├── components/       # UI modules (scoreboard, feed, chat, ask, etc.)
│   │   ├── context/          # AuthContext
│   │   ├── hooks/            # useMatchSocket, useMatchFeed
│   │   └── pages/            # Route-level pages
│   ├── .env.example
│   ├── index.html
│   ├── package.json
│   └── vite.config.js
├── ARCHITECTURE.md
├── DATABASE_SCHEMA.md
├── API_CONTRACT.md
├── WEBSOCKET_DESIGN.md
├── IMPLEMENTATION_PLAN.md
├── .gitignore
└── README.md
```

## Prerequisites for Next Phases

- **Python 3.11+** (verified: `3.11.9`)
- **Node.js 20 LTS+** and `npm` (required for Phase 7 frontend)
- **MongoDB** (MongoDB Atlas free M0 tier or Docker `mongo:7`)
- **Google Gemini API key** (stored strictly in `backend/.env`)

## Backend Startup & Testing

### Configure environment
Copy `backend/.env.example` to `backend/.env` and set `MONGODB_URI`, `MONGODB_DB_NAME`, and a strong random 32+ char `JWT_SECRET_KEY`. Optional: set `SEED_ADMIN_EMAIL` and `SEED_ADMIN_PASSWORD` to seed an initial admin account. Never commit `.env` files.

### Start the backend (single worker)
```powershell
cd backend
.\.venv\Scripts\uvicorn.exe app.main:app --host 0.0.0.0 --port 8000 --workers 1
```
On startup, the backend automatically:
1. Connects to MongoDB via async Motor and verifies connectivity with `ping`.
2. Ensures all 11 application indexes across the 6 collections.
3. Seeds the optional admin account idempotently (if configured).
4. Ensures the `demo` match exists (resuming and reconciling state without duplicating or resetting it).
5. Starts the continuous `demo` match simulator (`SIMULATOR_ENABLED=true`, default `3.0s` interval).

### Run tests
```powershell
cd backend

# All tests (unit, FakeDatabase, WebSocket, and real MongoDB Atlas integration)
.\.venv\Scripts\python.exe -m pytest -v

# Unit & FakeDatabase tests only (skip live Atlas)
.\.venv\Scripts\python.exe -m pytest -v -m "not atlas"

# Real MongoDB Atlas integration tests only (uses isolated DB: krikbuzz_live_test_phase3)
.\.venv\Scripts\python.exe -m pytest -v -m atlas
```

## Phase 3 Highlights

- **Cricket scoring (`backend/app/services/cricket_rules.py`):** Tracks integer `legal_balls`, derives `overs_display` and `run_rate` from legal balls only, separates `runs_batter` from `extras` (`wides`, `no_balls`, `byes`, `leg_byes`), treats wides/no-balls as illegal and byes/leg-byes as legal, rotates strike and bowler after 6 legal balls, and validates contradictory delivery payloads. Penalty runs are not part of the current schema.
- **Atomicity & recovery (`backend/app/services/match_service.py`):** Uses a per-match `asyncio.Lock`, atomic `matches.last_seq` `$inc` via `find_one_and_update`, compound unique index `(match_id, seq)` on `balls`, and startup `reconcile_match_state`. No MongoDB multi-document transactions are required (compatible with standalone MongoDB and Atlas).
- **Demo simulator (`backend/app/services/simulator_service.py`):** Runs continuously on startup via the shared `MatchService.record_ball` path, advances innings (`1` ↔ `2`) and `cycle` (`1, 2, 3...`) on 20 overs or 10 wickets while keeping `seq` monotonically increasing, recovers from transient tick errors, and shuts down cleanly.
- **Zero-gap WebSocket replay (`backend/app/ws/manager.py`, `backend/app/api/routes/ws.py`):** Implements register-first, buffer-during-replay, `seq` deduplication, strict ascending ordering, single-writer outbound queues, slow-client eviction, and heartbeat `ping`/`pong`.

## Phase 4 Highlights

- **Over-based predictions (`POST /api/matches/{id}/predictions`):** Authenticated fans predict `0-5`, `6-10`, or `11+` for a 1-indexed over (`1..max_overs`) in the active innings. Enforces server-side locking under the shared per-match `asyncio.Lock` + MongoDB ACID transaction using both `delivery_attempt_in_over` and persisted `balls` (wides and no-balls lock the over immediately; locked/duplicate returns HTTP `409`).
- **Scoring & idempotency:** Exact = `10`, adjacent = `3`, incorrect = `0` over ordered buckets `0-5 → 6-10 → 11+`, summing `runs_total` across all deliveries including extras. Scores atomically inside the `record_ball` transaction on over completion or innings end (final partial over); voids unstarted future overs. Conditional `pending -> scored` transitions prevent double-awarding on retries or restarts.
- **Cumulative leaderboard (`GET /api/matches/{id}/leaderboard`):** Public, cumulative per `match_id` across repeated simulator cycles, deterministically ranked (`total_points` DESC, `correct_predictions` DESC, `partial_predictions` DESC, `total_predictions` ASC, `updated_at` ASC, `display_name` ASC, `user_id` ASC), and exposes no private user fields.

## Phase 5 Highlights

- **Live match chat (`POST /api/matches/{id}/chat`):** Authenticated `fan` and `admin` users can send trimmed non-empty messages (`1..300` chars). Persisted strictly after moderation and broadcast only to clients watching that specific match (`chat_message` WS event).
- **Fail-closed Gemini AI moderation (`backend/app/services/moderation_service.py`):** Uses `google-genai` async client with `GEMINI_MODEL` (default `gemini-2.5-flash`), structured JSON output (`ModerationDecision`), and XML-delimited untrusted text wrapping to defend against prompt injection. Missing `GEMINI_API_KEY`, timeouts, API/quota errors, or malformed JSON fail closed with HTTP `503` (never silently allow). Blocked messages return HTTP `422` and are never stored or broadcast.
- **Atomic rate limiting:** Maximum **5 accepted messages per user per match** in any rolling **10-second window** (HTTP `429` + `Retry-After` header). Enforced before calling Gemini and committed atomically inside a MongoDB ACID transaction using `chat_rate_limits` alongside `chat_messages`.

## Phase 6 Highlights

- **Non-blocking AI commentary (`backend/app/services/commentary_worker.py`):** Runs in a bounded background `asyncio.Queue` task triggered strictly after DB commit, WS `ball` broadcast, and lock release. Persists `generated`/`failed` conditionally on `balls` (`commentary_status`), prevents duplicate generation, recovers `pending` balls on startup, emits `commentary_update` after persistence, and exposes bounded `GET /api/matches/{id}/commentary`.
- **Grounded Ask the Match (`POST /api/matches/{id}/ask`):** Requires JWT (`fan` or `admin`). Computes exact statistics (runs, wickets, overs, run rate, extras, fours/sixes, batter/bowler stats, last over, previous innings summary) in Python from MongoDB, wraps untrusted questions safely, strips hallucinated citations, refuses unsupported questions (`supported: false`), and returns HTTP `503` if Gemini is unavailable.
- **Gemini configuration:** Add `GEMINI_API_KEY=your_actual_key` to `backend/.env` (never commit `.env`). Optional settings: `GEMINI_MODEL` (`gemini-2.5-flash`), `GEMINI_TIMEOUT_SECONDS` (`8.0`), `COMMENTARY_ENABLED` (`true`), `COMMENTARY_QUEUE_MAXSIZE` (`200`).

## Phase 7 — Frontend Setup, Testing & Startup

### Configure environment
Copy `frontend/.env.example` to `frontend/.env`:
```env
VITE_API_BASE_URL=http://localhost:8000
VITE_WS_BASE_URL=ws://localhost:8000
```

### Install, test, build & run
```powershell
cd frontend
npm install
npm test
npm run build
npm run dev
```
Open `http://localhost:5173` while the FastAPI backend is running on `http://localhost:8000`.

### Frontend highlights
- **Pages:** Match Dashboard (`/`), Live Match Centre (`/matches/:id`), Login (`/login`), Registration (`/register`), and protected Profile (`/profile`).
- **Realtime:** `useMatchSocket` + `useMatchFeed` implement `/ws?matchId={id}&since={lastSeq}` with `sync_start`/`ball`/`replay_complete`, `commentary_update`, `chat_message`, `prediction_settled`, `leaderboard_update`, `match_cycle_reset`, `ping`/`pong`, `Map<seq, ball>` deduplication, `sessionStorage` sequence persistence, exponential backoff with jitter, and REST polling fallback.
- **Interactive panels:** Over predictions + cumulative leaderboard, moderated live chat with `422`/`429` countdown/`503` feedback, grounded Ask the Match with citations, and admin-only simulator controls (RBAC enforced server-side).
- **Accessibility & responsiveness:** Mobile-first dark navy/lime broadcast design, zero horizontal overflow, skip link, keyboard focus rings, `aria-live="polite"` scoreboard updates, and `prefers-reduced-motion` support.
