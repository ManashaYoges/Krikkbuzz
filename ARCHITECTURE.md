# Krikbuzz Live — System Architecture (`ARCHITECTURE.md`)

> **Phase 1 deliverable** — Architecture & Project Foundation  
> Stack: React + Vite | Python + FastAPI | MongoDB | Native FastAPI WebSockets | Google Gemini API | JWT + Argon2id

---

## 1. Environment & Workspace Inspection

Inspection of `D:\ManashaYoges\Documents\Krikkbuzz` (empty workspace, Git not yet initialized):

| Tool / Runtime | Status | Version / Location | Notes |
|---|---|---|---|
| Python | Installed | `3.11.9` (`...\Python311\python.exe`) | Ready for backend venv & FastAPI |
| `pip` | Installed | `26.2.1` | `google-genai`, `pydantic`, `argon2-cffi`, `cryptography`, `httpx`, `websockets` already present globally |
| Git | Installed | `2.47.1.windows.2` (`D:\Programs\Git\cmd\git.exe`) | Ready for `git init` |
| Docker | Installed | `C:\ProgramData\chocolatey\bin\docker.exe` | Can run local MongoDB container if desired |
| WSL | Installed | `C:\WINDOWS\system32\wsl.exe` | Available |
| Node.js / `npm` | **Not found** | — | Must be installed (LTS 20+/22+) before Phase 2 frontend setup |
| `mongod` / `mongosh` | **Not found** | — | Use MongoDB Atlas (free M0) or Docker `mongo:7` |

Backend packages to install in a dedicated `.venv` (Phase 2): `fastapi`, `uvicorn[standard]`, `motor`, `pydantic-settings`, `pyjwt`, `argon2-cffi`, `google-genai`, `python-dotenv`, `pytest`, `pytest-asyncio`, `httpx`.

---

## 2. High-Level System Architecture

Krikbuzz Live follows a **single-process modular monolith** design with **no Redis or external message broker**, keeping deployment simple while strictly preserving sequence ordering and persistence.

```mermaid
flowchart LR
    subgraph Client["Frontend (React + Vite)"]
        UI["Mobile-First UI<br/>Scoreboard / Feed / Chat / Predict / Ask AI"]
        API_C["REST Client<br/>(fetch + JWT)"]
        WS_C["WebSocket Manager<br/>(since=seq, backoff, dedup)"]
    end

    subgraph Backend["Backend (FastAPI — Single Async Process)"]
        REST["REST Routers<br/>/api/*"]
        WS_EP["WebSocket Endpoint<br/>/ws?matchId&since"]
        AUTH["Auth & RBAC<br/>JWT + Argon2id"]
        CORE["Match Engine<br/>Ball Ingest + Scoreboard + Sequence"]
        PRED["Prediction Service<br/>Locking + Scoring + Leaderboard"]
        CHAT["Chat Service<br/>Sliding Window RL + Moderation"]
        CM["ConnectionManager<br/>Room Registry + Replay Buffer"]
        SIM["Demo Simulator<br/>asyncio.Task (3s loop)"]
        AI_Q["In-Process asyncio.Queue<br/>Commentary Jobs"]
        AI_W["Commentary Worker<br/>asyncio.Task"]
        AI_S["Gemini AI Service<br/>google-genai Async Client"]
    end

    DB[("MongoDB<br/>matches, balls, users,<br/>predictions, leaderboard,<br/>chat_messages")]
    GEMINI["Google Gemini API<br/>(gemini-2.5-flash)"]

    UI --> API_C --> REST
    UI --> WS_C <--> WS_EP
    REST --> AUTH
    REST --> CORE
    REST --> PRED
    REST --> CHAT
    REST --> AI_S
    WS_EP --> CM
    SIM --> CORE
    CORE --> DB
    CORE --> PRED
    CORE --> CM
    CORE --> AI_Q
    AI_Q --> AI_W --> AI_S
    AI_W --> DB
    AI_W --> CM
    PRED --> DB
    PRED --> CM
    CHAT --> AI_S
    CHAT --> DB
    CHAT --> CM
    AI_S --> GEMINI
```

### Core Architectural Principles

1. **Persist before broadcast**: Every delivery is written to MongoDB with an atomically allocated `seq` *before* any WebSocket fan-out. Realtime speed never compromises ordering or durability.
2. **Single source of truth for state**: Scoreboard aggregates (`runs`, `wickets`, `legal_balls`, `overs`, `run_rate`), `last_seq`, and prediction statuses live in MongoDB. Clients recover completely from any disconnect using `since={seq}`.
3. **Non-blocking AI commentary**: Gemini commentary runs asynchronously on a background worker queue. The live ball feed is pushed immediately with `commentary_status: "pending"`, then enriched via a `commentary_update` event once ready (or deterministic fallback on timeout/error).
4. **Synchronous moderation before persistence**: Chat messages are rate-limited in memory first (HTTP 429), then moderated synchronously (local filter + Gemini) so abusive content is rejected with **HTTP 422** before ever touching MongoDB or WebSockets.
5. **Server-enforced security**: Roles (`fan`, `admin`), prediction locking, over scoring, and sequence numbers are strictly server-controlled. Client inputs never determine roles, points, or `seq`.

---

## 3. Backend Module Responsibilities (`backend/app/`)

| Module | Responsibility |
|---|---|
| `core/config.py` | Pydantic `Settings` loaded from env vars; fails fast if required secrets are missing. |
| `core/logging.py` | Structured logging configuration (timestamp, level, logger, request/match context, secret redaction). |
| `core/security.py` | Argon2id password hashing/verification, HS256 JWT encode/decode, `get_current_user` & `require_admin` FastAPI dependencies. |
| `core/database.py` | Motor `AsyncIOMotorClient` lifecycle, database getter, startup index creation, clean shutdown. |
| `models/` | Pydantic schemas for request validation, response serialization, and internal domain objects. |
| `repositories/` | Focused MongoDB data-access helpers (matches, balls, users, predictions, leaderboard, chat). Keeps queries out of routers. |
| `services/match_service.py` | Atomic `seq` allocation, cricket scoreboard math (legal overs, extras, run rate), ball persistence, replay query. |
| `services/simulator_service.py` | Continuous `demo` match background task (<= 3s interval, infinite innings/cycle loop preserving monotonic `seq`). |
| `services/prediction_service.py` | Over validation/locking rules, idempotent prediction settlement, leaderboard upsert, WS event trigger. |
| `services/chat_service.py` | In-memory sliding-window rate limiter (5 msgs / 10s / user), two-stage moderation, persistence, WS broadcast. |
| `services/ai_service.py` | Async Google Gemini client wrapper for commentary generation, chat moderation, and database-grounded Ask the Match. |
| `services/commentary_worker.py` | `asyncio.Queue` consumer that enriches balls with Gemini commentary and pushes `commentary_update` events. |
| `ws/manager.py` | Match room registry, replay-to-live state machine (no gap/no dup), heartbeat pings, slow-client eviction. |
| `api/routes/` | Thin HTTP & WebSocket controllers implementing the exact API contract. |

---

## 4. Frontend Module Responsibilities (`frontend/src/`)

| Module | Responsibility |
|---|---|
| `api/client.js` | Fetch wrapper adding `Authorization: Bearer <token>`, centralized JSON/error parsing (401/422/429/5xx). |
| `api/endpoints.js` | Typed/structured API functions matching `API_CONTRACT.md` one-to-one. |
| `context/AuthContext.jsx` | JWT session management, user role state, login/signup/logout, automatic token expiry handling. |
| `hooks/useMatchSocket.js` | WebSocket lifecycle with `since={lastSeq}`, exponential backoff + jitter, heartbeat `pong`, `seq` deduplication, gap fallback to REST. |
| `hooks/useMatchFeed.js` | Coordinates initial match/ball fetch, live ball stream, commentary patching, scoreboard updates, and leaderboard updates. |
| `components/layout/` | Mobile-first responsive shell, accessible header, skip link, status banner (`Live` / `Reconnecting` / `Offline`). |
| `components/scoreboard/` | Live score card (runs/wickets, legal overs, CRR, cycle/innings, recent over chips, `aria-live="polite"`). |
| `components/feed/` | Chronological ball-by-ball cards with outcome badges, seq tags, commentary status shimmer/fallback. |
| `components/predictions/` | Over selector (showing locked vs open state), prediction form, history chips, and live leaderboard tab. |
| `components/chat/` | Realtime fan chat panel with rate-limit countdown feedback and HTTP 422 moderation rejection alerts. |
| `components/ask/` | Grounded "Ask the Match" drawer/panel displaying cited sequence references and loading/error states. |
| `components/admin/` | Admin-only simulation control panel (only rendered for `admin`, independently enforced server-side). |

---

## 5. Authentication, Authorization & Role Enforcement (M1)

### Password Storage
- **Argon2id** via `argon2-cffi` (`PasswordHasher`). No plaintext storage; constant-time verification.

### JWT Token Design
- Algorithm: `HS256` with high-entropy `JWT_SECRET_KEY` (minimum 32 chars in production).
- Claims:
  - `sub`: MongoDB user `_id` string
  - `email`: user email
  - `username`: display name
  - `role`: `"fan"` or `"admin"`
  - `iat`: issued-at Unix timestamp
  - `exp`: expiration Unix timestamp (default 24 hours, configurable via `JWT_EXPIRE_MINUTES`)
- Transport: `Authorization: Bearer <token>` header for REST; optional `?token=<jwt>` query param for WebSocket (never logged).

### Role Enforcement Matrix

| Capability | Unauthenticated | `fan` | `admin` | Enforcement |
|---|---|---|---|---|
| `GET /api/health` | Allowed | Allowed | Allowed | Public |
| `POST /api/auth/signup`, `login` | Allowed | Allowed | Allowed | Public (`signup` **always** assigns `role: "fan"`) |
| `GET /api/matches`, `balls`, `leaderboard` | Allowed | Allowed | Allowed | Public read |
| `WS /ws?matchId=...&since=...` | Allowed (read-only) | Allowed | Allowed | Public read stream |
| `POST /api/matches/{id}/predictions` | 401 | Allowed | Allowed | `get_current_user` |
| `POST /api/matches/{id}/chat` | 401 | Allowed | Allowed | `get_current_user` + RL + Moderation |
| `POST /api/matches/{id}/ask` | 401 | Allowed | Allowed | `get_current_user` |
| `POST /api/matches/{id}/simulate` | 401 | **403** | Allowed | `require_admin` dependency (checks DB/verified claim) |

### Admin Provisioning
- `POST /api/auth/signup` ignores any `role` field in the request body (explicit Pydantic schema exclusion + server hardcoding `role="fan"`).
- Initial admin user is created on startup via `backend/app/core/seed.py` only when `SEED_ADMIN_EMAIL` and `SEED_ADMIN_PASSWORD` are set in environment variables and the account does not already exist.

---

## 6. Asynchronous AI Architecture (M5 & M6)

```mermaid
flowchart TD
    B["Ball Persisted (seq=N)<br/>commentary_status='pending'"] --> WS1["Broadcast 'ball' event immediately<br/>(zero AI latency)"]
    B --> Q["asyncio.Queue.put((match_id, seq))"]
    Q --> W["Commentary Worker<br/>(timeout=8s, max_queue=200)"]
    W --> G1["Gemini API<br/>(gemini-2.5-flash)"]
    G1 -->|Success| U1["Update MongoDB ball<br/>status='ready'"]
    G1 -->|Timeout / Error / No Key| U2["Update MongoDB ball<br/>status='fallback' (template)"]
    U1 --> WS2["Broadcast 'commentary_update'"]
    U2 --> WS2

    C["POST /chat"] --> RL{"Rate Limit<br/>5 msgs / 10s"}
    RL -->|Exceeded| R429["HTTP 429 + Retry-After"]
    RL -->|OK| F1{"Deterministic<br/>Abuse Filter"}
    F1 -->|Blocked| R422A["HTTP 422 Moderation"]
    F1 -->|Pass| G2["Gemini Moderation<br/>(timeout=4s, JSON)"]
    G2 -->|Flagged| R422B["HTTP 422 Moderation"]
    G2 -->|Allowed / Degraded| SAVE["Save Chat -> Broadcast"]

    A["POST /ask"] --> AGG["MongoDB Grounding Query<br/>(scoreboard + recent 30 balls +<br/>wickets + boundaries)"]
    AGG --> G3["Gemini QA (timeout=12s)<br/>Strict ground-only prompt"]
    G3 --> ANS["Return answer + cited seq list"]
```

### Guardrails & Degradation Policy
- **Ball commentary**: Queue is bounded (`maxsize=200`); if full, oldest pending jobs aren't allowed to stall ingestion — a fallback is immediately assigned and logged.
- **Chat moderation**: Check rate limit *before* calling Gemini so floods never burn API quota. Local deterministic filter catches obvious profanity/hate/spam immediately. On Gemini API outage, configurable `MODERATION_FAIL_CLOSED` (default `false` in demo with local filter still active, logged as `moderation_source: "fallback_local"`).
- **Ask the Match**: Prompt explicitly forbids inventing players, runs, or events outside the provided JSON snapshot. Returns `citations: [{ seq, over_ball }]` and handles empty match state cleanly.
- **Rate-limit note**: Because Phase 1 uses no Redis, the chat rate limiter uses an in-memory `collections.deque` per `user_id` protected by single-event-loop async execution.

---

## 7. Cricket Rules & Demo Match Loop (`demo`)

- **Match ID**: `"demo"` (always seeded idempotently on server startup).
- **Delivery interval**: `SIMULATOR_INTERVAL_SECONDS=3.0` (must be `<= 3.0` so at least one delivery occurs every 3 seconds).
- **Delivery types**:
  - Legal (`legal_ball = true`): `dot` (0), `single` (1), `double` (2), `triple` (3), `four` (4), `six` (6), `wicket` (0 + wicket), `bye`, `leg_bye`.
  - Extra (`legal_ball = false`): `wide` (1+ runs), `no_ball` (1+ runs).
- **Over & scoreboard math**:
  - `overs_display = f"{legal_balls // 6}.{legal_balls % 6}"`
  - `run_rate = round(runs / (legal_balls / 6), 2)` if `legal_balls > 0` else `0.0`
  - `current_over = (legal_balls // 6) + 1` (1-indexed over currently being bowled)
  - `ball_in_over = (legal_balls % 6) + 1` for the next delivery
- **Continuous looping**: When an innings reaches 20 overs (`legal_balls == 120`) or 10 wickets (`wickets == 10`), the simulator starts a new **cycle/innings** (`cycle += 1`, resetting `runs`, `wickets`, `legal_balls` to `0`) while **`seq` continues increasing monotonically forever**. Predictions are scoped by `(match_id, cycle, over)` so prior cycle predictions never collide.

---

## 8. Environment Variables & Deployment Requirements

### Backend (`backend/.env`)

| Variable | Required | Default | Description |
|---|---|---|---|
| `APP_ENV` | No | `development` | `development` / `staging` / `production` |
| `PORT` | No | `8000` | Server bind port |
| `CORS_ORIGINS` | Yes (prod) | `http://localhost:5173` | Comma-separated allowed frontend origins |
| `MONGODB_URI` | Yes | `mongodb://localhost:27017` | MongoDB local or Atlas connection URI |
| `MONGODB_DB_NAME` | No | `krikbuzz_live` | Target database name |
| `JWT_SECRET_KEY` | Yes | — | High-entropy random secret (>= 32 chars) |
| `JWT_ALGORITHM` | No | `HS256` | JWT signing algorithm |
| `JWT_EXPIRE_MINUTES` | No | `1440` | Token TTL in minutes |
| `GEMINI_API_KEY` | Yes (for AI) | `""` | Google Gemini API key (backend only!) |
| `GEMINI_MODEL` | No | `gemini-2.5-flash` | Gemini model identifier |
| `GEMINI_TIMEOUT_SECONDS` | No | `8.0` | Timeout for commentary calls |
| `MODERATION_TIMEOUT_SECONDS` | No | `4.0` | Timeout for chat moderation calls |
| `MODERATION_FAIL_CLOSED` | No | `false` | If `true`, reject chat with 503 when Gemini is unreachable |
| `SIMULATOR_ENABLED` | No | `true` | Auto-start `demo` simulator on FastAPI lifespan startup |
| `SIMULATOR_INTERVAL_SECONDS` | No | `3.0` | Seconds between simulated deliveries (`<= 3.0`) |
| `SEED_ADMIN_EMAIL` | No | `""` | Optional initial admin account email |
| `SEED_ADMIN_PASSWORD` | No | `""` | Optional initial admin account password |
| `LOG_LEVEL` | No | `INFO` | `DEBUG` / `INFO` / `WARNING` / `ERROR` |

### Frontend (`frontend/.env`)

| Variable | Required | Default | Description |
|---|---|---|---|
| `VITE_API_BASE_URL` | Yes | `http://localhost:8000` | Backend HTTP origin (no trailing slash) |
| `VITE_WS_BASE_URL` | Yes | `ws://localhost:8000` | Backend WS origin (`wss://` in production) |

> **Security rule**: Never place `GEMINI_API_KEY`, `JWT_SECRET_KEY`, `MONGODB_URI`, or admin passwords in any `VITE_*` variable or commit `.env` files to Git.

### Deployment Considerations
- **Single-worker process** initially (`uvicorn app.main:app --workers 1`) so the simulator loop, commentary queue, in-memory WebSocket rooms, and chat rate limiter share state consistently.
- **Target hosting**:
  - Backend: Render / Railway / Fly.io container or VM with persistent WebSocket support and zero cold-start sleep for live simulator.
  - Database: MongoDB Atlas (M0 free tier or dedicated).
  - Frontend: Vercel / Netlify static Vite build configured with `VITE_API_BASE_URL` and `VITE_WS_BASE_URL`.
- **Health monitoring**: Platform readiness probe targets `GET /api/health` (checks MongoDB ping + simulator status).
