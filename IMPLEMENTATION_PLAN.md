# Krikbuzz Live — Phased Implementation Plan (`IMPLEMENTATION_PLAN.md`)

A controlled, verifiable rollout covering **M1–M7**. Each phase ends with explicit verification checks before advancing to the next.

---

## Phase Overview

| Phase | Focus | Requirements | Gate Criteria |
|---|---|---|---|
| **Phase 1** *(Current)* | Architecture, contracts, project scaffold | All (Foundation) | Docs & clean folder structure approved |
| **Phase 2** | Backend core, MongoDB, Auth & RBAC | **M1** | Health, signup/login, JWT, fan vs admin 403 tests pass |
| **Phase 3** | Match engine, `demo` simulator, ball feed, WS replay | **M2, M3** | Continuous 3s loop, exact scoreboard math, reconnect replay with zero gaps/dups verified |
| **Phase 4** | Predictions, locking, scoring & leaderboard | **M4** | Lock enforcement, idempotent over scoring, live WS leaderboard updates verified |
| **Phase 5** | Realtime fan chat, 5/10s rate limit & Gemini moderation | **M5** | 6th msg in 10s returns 429, abusive msg returns 422 and never persists/broadcasts |
| **Phase 6** | Non-blocking AI commentary & grounded Ask the Match | **M6** | Live feed unaffected by Gemini latency/failure; cited DB-grounded answers verified |
| **Phase 7** | React + Vite UI (mobile-first, accessible, polished) | **M7** + full integration | Responsive layouts, loading/empty/error states, keyboard nav, ARIA live regions verified |
| **Phase 8** | End-to-end QA, security audit, docs & deployment | All | Clean Git history, full test suite green, live env deployment verified |

---

## Detailed Phase Breakdown

### Phase 2 — Backend Core, Database & Authentication (M1)
- Create Python `.venv`, install `backend/requirements.txt`.
- Implement `core/config.py`, `core/logging.py`, `core/database.py` (Motor + startup indexes), `core/security.py` (Argon2id + JWT HS256).
- Implement `repositories/user_repository.py`, `services/auth_service.py`.
- Wire FastAPI app factory (`app/main.py`) with lifespan, CORS, global exception handlers, and routes:
  - `GET /api/health`
  - `POST /api/auth/signup` (always `role="fan"`)
  - `POST /api/auth/login`
- Add optional idempotent admin seed (`SEED_ADMIN_EMAIL` / `SEED_ADMIN_PASSWORD`).
- **Verification**: `pytest` covering signup/login/duplicate email/weak password/invalid JWT/role enforcement (`role` spoof in signup ignored).

### Phase 3 — Match Engine, Demo Simulator & WebSocket Replay (M2, M3)
- Implement `repositories/match_repository.py`, `repositories/ball_repository.py`.
- Implement `services/match_service.py`:
  - Per-match `asyncio.Lock` + atomic `matches.last_seq` `$inc`
  - Cricket rules: legal balls vs wides/no-balls, `overs_display`, `run_rate`, wicket/over rollover into new `cycle`
- Implement `services/simulator_service.py` (infinite `demo` loop, `interval <= 3.0s`).
- Implement `ws/manager.py` (register-first, buffer-during-replay, dedup flush, heartbeat pings, slow-client close).
- Wire routes:
  - `GET /api/matches`
  - `GET /api/matches/{id}/balls?since={seq}`
  - `WS /ws?matchId={id}&since={seq}`
  - `POST /api/matches/{id}/simulate` (`require_admin`)
- **Verification**:
  - Unit tests for scoreboard math (wides, no-balls, byes, 6th ball rollover, run rate at 0 balls).
  - Integration test: disconnect at `seq=N`, emit 5 balls, reconnect with `since=N` → all 5 balls received once in strict order.
  - Admin vs fan RBAC test on `/simulate` (401 unauth, 403 fan, 201 admin).

### Phase 4 — Over-Based Predictions, Locking, Scoring & Leaderboard (M4) *(Completed)*
- Implemented `models/prediction.py`, `repositories/prediction_repository.py`, `repositories/leaderboard_repository.py`.
- Implemented `services/prediction_service.py`:
  - Shared per-match lock + MongoDB ACID txn checking both `delivery_attempt_in_over` and persisted `balls` (wides/no-balls lock immediately; HTTP `409` on locked/duplicate).
  - Non-overlapping ordered buckets `0-5 → 6-10 → 11+` scored `10` (exact) / `3` (adjacent) / `0` (miss) over ALL deliveries including extras.
  - Idempotent conditional transition (`pending -> scored`) + atomic cumulative leaderboard upsert inside the `record_ball` transaction, covering both 6th legal balls and final partial overs when an innings ends; future unstarted overs voided (`status: "void"`).
  - Startup reconciliation (`reconcile_pending_predictions`) + `prediction_settled` / `leaderboard_update` WS broadcasts after commit.
- Wired routes:
  - `POST /api/matches/{id}/predictions` (auth required)
  - `GET /api/matches/{id}/leaderboard` (public, cumulative per match, deterministic tie-breaking, no private fields)
- **Verification**: Tests covering creation/validation, wide/no-ball locking, race serialization, 10/3/0 scoring boundaries, extras, partial overs, idempotency, tie-breaking, privacy, restart persistence, and real Atlas ACID transaction rollback.

### Phase 5 — Realtime Fan Chat, Rate Limiting & AI Moderation (M5) *(Completed)*
- Implemented `models/chat.py`, `repositories/chat_repository.py`, `services/moderation_service.py`, `services/chat_service.py`, `api/routes/chat.py`.
- Mandatory **fail-closed** Gemini AI moderation (`GeminiModerationService`, structured JSON `ModerationDecision`, prompt-injection delimiters, HTTP `503` on missing key/timeout/error/malformed JSON, HTTP `422` on blocked message).
- Atomic rolling **5 accepted messages / 10s per user per match** rate limit (`chat_rate_limits` updated in the same MongoDB ACID txn as `chat_messages` insert; HTTP `429` + `Retry-After`, checked before Gemini to protect quota).
- Match-isolated `chat_message` WebSocket broadcast strictly after commit.
- **Verification**: Mocked moderation & API tests, concurrent burst (8 requests → 5×`201`, 3×`429`), WS match isolation, and isolated Atlas txn rollback test (`krikbuzz_live_test_phase5`).

### Phase 6 — Asynchronous AI Commentary & Grounded Ask the Match (M6) *(Completed)*
- Implemented `models/ai.py`, `services/ai_service.py`, `services/commentary_worker.py`, `services/ask_service.py`, `api/routes/ai.py`.
- Non-blocking `CommentaryWorker` (`asyncio.Queue`, bounded `COMMENTARY_QUEUE_MAXSIZE=200`, dedup set, recent-line repetition guard) triggered via `MatchService` post-commit hook *after* releasing the per-match lock; never blocks `record_ball` or delays WS `ball` broadcasts.
- Conditional DB update (`commentary_status in ["pending", "failed"]`) ensures at most one accepted `"generated"` line per ball, supports retrying `"failed"` items, and recovers `"pending"` items on startup without regenerating completed commentary.
- Broadcasts `commentary_update` strictly after persistence; exposes bounded `GET /api/matches/{id}/commentary`.
- `POST /api/matches/{id}/ask` (JWT required, `fan` and `admin`) computes exact cricket stats in Python from persisted MongoDB data, wraps `<match_context>` + `<untrusted_question>`, filters hallucinated citations, refuses unsupported questions (`supported: false`), and fails safely with HTTP `503` when Gemini is unavailable/unconfigured.
- **Verification**: Mocked commentary/QA tests (non-blocking gate test, persist-before-broadcast, dedup, retry, recovery, history bounds/isolation, grounding stats, previous innings isolation, prompt-injection neutralization, unsupported refusal, 503 safety) and isolated Atlas tests (`krikbuzz_live_test_phase6`).

### Phase 7 — Responsive Accessible Frontend (M7) *(Completed)*
- Installed Node.js LTS + frontend dependencies (`react`, `vite`, `tailwindcss`, `lucide-react`, `vitest`, `@testing-library/react`).
- Configured Vite + Tailwind CSS dark navy/lime broadcast design system with `prefers-reduced-motion` support, focus rings, skip link, and responsive mobile-first layouts.
- Implemented `api/client.js`, `api/endpoints.js`, `context/AuthContext.jsx`, `context/RouterContext.jsx`, `hooks/useMatchSocket.js`, `hooks/useMatchFeed.js`.
- Implemented pages (`MatchesDashboardPage`, `LiveMatchPage`, `LoginPage`, `RegisterPage`, protected `ProfilePage`) and reusable components:
  - `ScoreboardCard`, `PreviousInningsBar`, `RecentBallsStrip`, `MatchStatsCard`, `ConnectionBanner`
  - `BallFeed`, `BallItem` (async commentary status + cycle dividers)
  - `PredictionPanel`, `LeaderboardPanel`
  - `ChatPanel` (REST/WS dedup, 422 moderation rejection, 429 retry countdown, 503 unavailable)
  - `AskMatchPanel` (suggested questions, citations, `supported: false` & 503 states)
  - `AdminSimulatePanel` (admin-only UI, server-side RBAC enforced)
- **Verification**: 30 frontend tests passing (Vitest + RTL), Vite production build clean, 126 backend regression tests passing, live backend + frontend preview smoke test verified.

### Phase 8 — QA, Hardening & Deployment Readiness
- Run full backend `pytest` suite and frontend build/lint checks.
- Verify no secrets committed (`git status`, `.gitignore` audit, `.env.example` check).
- Document local startup steps, demo credentials policy, and production deploy guide in `README.md`.
- Initialize Git repo, commit cleanly, and push to GitHub (when remote is provided).
