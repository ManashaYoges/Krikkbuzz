# Krikbuzz Live — API Contract (`API_CONTRACT.md`)

Base URL (dev): `http://localhost:8000`  
Content-Type: `application/json`  
Auth Header: `Authorization: Bearer <access_token>`

> All 11 mandatory endpoints below match the required contract verbatim. Do **not** rename paths or introduce alternate endpoints for these operations.

---

## Common Error Format

```json
{
  "detail": "Human-readable explanation",
  "code": "MACHINE_READABLE_CODE"
}
```

| HTTP Status | Meaning |
|---|---|
| `400` | Invalid request / business rule violation (e.g., prediction over already locked) |
| `401` | Missing, malformed, or expired JWT |
| `403` | Authenticated user lacks required role (e.g., fan calling `/simulate`) |
| `404` | Match or resource not found |
| `409` | Duplicate conflict (e.g., email already registered, prediction already placed for over) |
| `422` | Schema validation error OR **chat message blocked by AI moderation** |
| `429` | Rate limit exceeded (chat > 5 messages / 10s); includes `Retry-After` header |
| `500` | Unexpected server error (sanitized message; no stack trace) |

---

## 1. `GET /api/health`

**Auth:** Public

**Response `200 OK`:**
```json
{
  "status": "ok",
  "service": "krikbuzz-live",
  "database": "connected",
  "simulator": {
    "enabled": true,
    "running": true,
    "match_id": "demo",
    "interval_seconds": 3.0
  },
  "timestamp": "2026-12-21T10:35:00Z"
}
```

---

## 2. `POST /api/auth/signup`

**Auth:** Public  
**Security note:** Server **always** assigns `"role": "fan"`. Any extra fields such as `"role"` supplied by the client are rejected with HTTP `422` (`extra="forbid"`).

**Request Body:**
```json
{
  "email": "fan@example.com",
  "username": "CricketFan07",
  "password": "StrongPassword123!"
}
```

Validation:
- `email`: valid email format
- `username`: 3–30 chars, alphanumeric + underscore/space
- `password`: min 8 chars, max 128 chars

**Response `201 Created`:**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in": 86400,
  "user": {
    "id": "67668e3b...",
    "email": "fan@example.com",
    "username": "CricketFan07",
    "role": "fan"
  }
}
```

**Errors:** `409` email already exists, `422` validation error.

---

## 3. `POST /api/auth/login`

**Auth:** Public

**Request Body:**
```json
{
  "email": "fan@example.com",
  "password": "StrongPassword123!"
}
```

**Response `200 OK`:**
```json
{
  "access_token": "eyJhbGciOiJIUzI1NiIs...",
  "token_type": "bearer",
  "expires_in": 86400,
  "user": {
    "id": "67668e3b...",
    "email": "fan@example.com",
    "username": "CricketFan07",
    "role": "fan"
  }
}
```

**Errors:** `401` invalid credentials (generic message to prevent account enumeration).

---

## 4. `GET /api/matches`

**Auth:** Public

**Response `200 OK`:**
```json
{
  "matches": [
    {
      "id": "demo",
      "title": "India vs Australia — Demo T20",
      "format": "T20",
      "status": "live",
      "venue": "Krikbuzz Arena (Simulated)",
      "max_overs": 20,
      "teams": {
        "batting": { "code": "IND", "name": "India" },
        "bowling": { "code": "AUS", "name": "Australia" }
      },
      "cycle": 1,
      "last_seq": 14,
      "scoreboard": {
        "runs": 22,
        "wickets": 1,
        "legal_balls": 14,
        "overs_display": "2.2",
        "run_rate": 9.43,
        "extras": 2,
        "current_over": 3,
        "next_ball_in_over": 3,
        "fours": 2,
        "sixes": 1,
        "striker": "V. Kohli",
        "non_striker": "R. Sharma",
        "bowler": "M. Starc",
        "last_ball_summary": "1 run"
      },
      "is_demo": true,
      "updated_at": "2026-12-21T10:35:12Z"
    }
  ]
}
```

---

## 5. `GET /api/matches/{id}/balls?since={seq}`

**Auth:** Public  
**Query Parameters:**
- `since` (int, default `0`, min `0`): Return all deliveries with `seq > since` in strictly ascending `seq` order.
- `limit` (int, optional, default `200`, max `500`): Caps page size for very large catch-ups.

**Response `200 OK`:**
```json
{
  "match_id": "demo",
  "since": 12,
  "latest_seq": 14,
  "has_more": false,
  "scoreboard": {
    "runs": 22,
    "wickets": 1,
    "legal_balls": 14,
    "overs_display": "2.2",
    "run_rate": 9.43,
    "current_over": 3
  },
  "balls": [
    {
      "seq": 13,
      "cycle": 1,
      "over": 3,
      "ball_in_over": 1,
      "delivery_attempt": 1,
      "over_ball_label": "2.1",
      "is_legal": true,
      "event_type": "dot",
      "runs_batter": 0,
      "runs_extra": 0,
      "runs_total": 0,
      "extra_type": null,
      "is_wicket": false,
      "wicket_kind": null,
      "batter": "V. Kohli",
      "bowler": "M. Starc",
      "description": "Defended solidly back to the bowler.",
      "scoreboard_snapshot": {
        "runs": 21,
        "wickets": 1,
        "legal_balls": 13,
        "overs_display": "2.1",
        "run_rate": 9.69
      },
      "commentary": "Good disciplined line from Starc, Kohli respects it.",
      "commentary_status": "ready",
      "created_at": "2026-12-21T10:35:09Z"
    }
  ]
}
```

**Errors:** `404` match not found, `422` invalid query param.

---

## 6. `WS /ws?matchId={id}&since={seq}`

Full event catalog, framing, replay algorithm, and heartbeat rules are defined in [WEBSOCKET_DESIGN.md](./WEBSOCKET_DESIGN.md).

---

## 7. `POST /api/matches/{id}/predictions`

**Auth:** Required (`fan` or `admin`)

**Over-numbering convention:** `over` is **1-indexed** (`1..max_overs`, matching `scoreboard.current_over` from the match engine).

**Request Body** (`extra="forbid"` — client-supplied `user_id`, `cycle`, `actual_runs`, `points`, or `status` are rejected with HTTP `422`):
```json
{
  "innings": 1,
  "over": 4,
  "bucket": "6-10"
}
```

Validation:
- `innings`: `1` or `2` (must match the match's active `innings`, else `409`)
- `over`: int `1..max_overs` (`422` otherwise)
- `bucket`: `"0-5"` | `"6-10"` | `"11+"` (ordered, non-overlapping)

**Server Locking Rules (enforced under shared per-match lock + MongoDB ACID txn):**
- Prediction targets the match's authoritative **active `cycle`** (never client-supplied).
- Rejected with `409` (`PREDICTION_INNINGS_LOCKED`) if `innings != match.innings`.
- Rejected with `409` (`PREDICTION_OVER_LOCKED`) if `over < current_over`, OR if `over == current_over` and any delivery attempt has started the over (`delivery_attempt_in_over > 0` or any ball exists in `balls` for `(match_id, cycle, innings, over)` — **wides and no-balls lock the over immediately**).
- Rejected with `409` (`PREDICTION_DUPLICATE`) if the user already submitted a prediction for `(match_id, cycle, innings, over)`.
- Rejected with `404` (`MATCH_NOT_FOUND`) for an unknown match, `401` when unauthenticated, `422` for invalid payloads.

**Response `201 Created`:**
```json
{
  "prediction": {
    "id": "67669...",
    "match_id": "demo",
    "cycle": 1,
    "innings": 1,
    "over": 4,
    "user_id": "67668...",
    "display_name": "CricketFan07",
    "bucket": "6-10",
    "status": "pending",
    "actual_runs": null,
    "actual_bucket": null,
    "result": null,
    "points": 0,
    "created_at": "2026-12-21T10:35:20Z",
    "scored_at": null
  }
}
```

**Scoring Rules (applied atomically at end of over, or on innings end for the final partial over):**
- `actual_runs` = sum of `runs_total` across ALL persisted deliveries in the over (including wides, no-balls, byes, leg-byes).
- Ordered buckets: `0-5` → `6-10` → `11+`.
- Exact bucket: **+10 points** (`result: "exact"`)
- Adjacent bucket: **+3 points** (`result: "partial"`)
- Incorrect bucket: **0 points** (`result: "miss"`)
- Unstarted future overs when an innings ends early are transitioned to `status: "void"`, `points: 0`.

---

## 8. `GET /api/matches/{id}/leaderboard`

**Auth:** Public  
**Scope:** **Cumulative per `match_id`** across repeated simulator cycles (individual predictions stay scoped to `(match_id, cycle, innings, over, user_id)`).  
**Query Parameters:**
- `limit` (int, optional, default `20`, max `100`)

**Tie-breaking order (deterministic):**
1. `total_points` DESC
2. `correct_predictions` DESC
3. `partial_predictions` DESC
4. `total_predictions` ASC
5. `updated_at` ASC
6. `display_name` ASC, `user_id` ASC

**Response `200 OK`:**
```json
{
  "match_id": "demo",
  "scope": "cumulative_match",
  "cycle": 1,
  "updated_at": "2026-12-21T10:42:00Z",
  "entries": [
    {
      "rank": 1,
      "user_id": "67668...",
      "display_name": "CricketFan07",
      "total_points": 33,
      "correct_predictions": 3,
      "partial_predictions": 1,
      "total_predictions": 5,
      "updated_at": "2026-12-21T10:42:00Z"
    }
  ]
}
```

**Errors:** `404` match not found. Privacy: never exposes email, password hash, JWT, or role.

---

## 9. `POST /api/matches/{id}/chat`

**Auth:** Required (`fan` or `admin`)  
**Rate Limit:** **5 accepted messages per user per match within any rolling 10-second window** (backed by per-`(match_id, user_id)` lock + MongoDB `chat_rate_limits` inside an ACID transaction). Rejected (`422`) and unavailable (`503`) requests do **not** consume a rate-limit slot.  
**Moderation:** Mandatory **fail-closed** Gemini AI moderation (`GEMINI_MODEL`, default `gemini-2.5-flash`) with structured JSON output (`ModerationDecision`) and prompt-injection delimiters **before** saving or broadcasting. Never silently allows messages if Gemini fails, times out, returns malformed JSON, or lacks an API key.

**Request Body** (`extra="forbid"`):
```json
{
  "text": "What a cover drive from Kohli!"
}
```

Validation:
- `text`: non-empty trimmed string, `1..300` chars (whitespace-only rejected with `422`).
- Unexpected/spoofed fields (`user_id`, `display_name`, `role`) rejected with `422`.

**Response `201 Created`:**
```json
{
  "message": {
    "id": "6766a...",
    "match_id": "demo",
    "user_id": "67668...",
    "display_name": "CricketFan07",
    "text": "What a cover drive from Kohli!",
    "moderation_source": "gemini",
    "created_at": "2026-12-21T10:36:01Z"
  }
}
```

**Errors:**
- **`401 Unauthorized`** — Missing/invalid/expired JWT.
- **`403 Forbidden`** — Authenticated user role not permitted to chat.
- **`404 Not Found`** — Match not found (`MATCH_NOT_FOUND`).
- **`422 Unprocessable Content`** — Invalid payload (`VALIDATION_ERROR`) OR message blocked by AI moderation:
  ```json
  {
    "detail": "Message blocked by moderation: prohibited content detected.",
    "code": "CHAT_MODERATION_BLOCKED",
    "reason": "abusive_content"
  }
  ```
- **`429 Too Many Requests`** — Exceeded 5 accepted messages / 10 seconds for `(match_id, user_id)`:
  ```json
  {
    "detail": "Rate limit exceeded. Maximum 5 messages per 10 seconds per match.",
    "code": "CHAT_RATE_LIMITED",
    "retry_after_seconds": 3.4
  }
  ```
  Header: `Retry-After: 4`
- **`503 Service Unavailable`** — Moderation service unconfigured, timed out, errored, or returned malformed output:
  ```json
  {
    "detail": "Chat moderation service is temporarily unavailable. Please try again shortly.",
    "code": "CHAT_MODERATION_UNAVAILABLE"
  }
  ```

---

## 10. `POST /api/matches/{id}/ask`

**Auth:** Required (`fan` or `admin`)

**Request Body** (`extra="forbid"`):
```json
{
  "question": "How many wickets have fallen and what is the current run rate?"
}
```

Validation:
- `question`: non-empty trimmed string, `3..300` chars.
- Unexpected/spoofed fields (`match_context`, `system_instruction`, `user_id`) rejected with `422`.

**Grounding Rules:**
- Backend computes exact runs, wickets, overs, run rate, extras, fours/sixes, batter/bowler stats, last over, and previous innings summary in Python from persisted MongoDB records.
- Gemini answers using ONLY the structured `<match_context>` (prompt-injection safe `<untrusted_question>` wrapper).
- Unsupported questions (weather, player thoughts, future predictions, personal opinions, unstored data) return `200 OK` with `supported: false` and `citations: []` rather than fabricating answers.
- Hallucinated `cited_seqs` not present in the retrieved DB context are stripped automatically.

**Response `200 OK`:**
```json
{
  "match_id": "demo",
  "question": "How many wickets have fallen and what is the current run rate?",
  "answer": "India have lost 1 wicket (22/1 in 2.2 overs) with a run rate of 9.43.",
  "supported": true,
  "citations": [
    { "seq": 14, "over_ball": "2.2", "event_type": "run" }
  ],
  "grounded_on_seq": 14,
  "cycle": 1,
  "innings": 1,
  "model": "gemini-2.5-flash",
  "fallback": false
}
```

**Errors:** `401` unauthorized, `404` match not found (`MATCH_NOT_FOUND`), `422` invalid question (`VALIDATION_ERROR`), `503` AI service unavailable (`ASK_SERVICE_UNAVAILABLE`).

---

## 10b. `GET /api/matches/{id}/commentary`

**Auth:** Public  
**Query Parameters:**
- `limit` (int, optional, default `50`, max `200`): Bounded count of most recent deliveries returned in ascending `seq` order.
- `cycle` (int, optional, min `1`): Filter to a specific match cycle.
- `innings` (int, optional, `1` or `2`): Filter to a specific innings.

**Response `200 OK`:**
```json
{
  "match_id": "demo",
  "cycle": null,
  "innings": null,
  "count": 1,
  "items": [
    {
      "seq": 25,
      "match_id": "demo",
      "cycle": 1,
      "innings": 1,
      "over": 5,
      "ball_in_over": 1,
      "over_ball_label": "4.1",
      "event_type": "four",
      "runs_total": 4,
      "is_wicket": false,
      "batter": "V. Kohli",
      "bowler": "M. Starc",
      "commentary": "V. Kohli drives M. Starc cleanly for four!",
      "commentary_status": "generated",
      "commentary_source": "gemini",
      "commentary_generated_at": "2026-12-21T10:36:12Z"
    }
  ]
}
```

**Errors:** `404` match not found, `422` invalid query parameters.

---

## 10c. `GET /api/matches/{id}/innings-summary`

**Auth:** Public  
**Query Parameters:**
- `innings` (int, optional, `1` or `2`): Target innings. Defaults to the match's active innings.
- `cycle` (int, optional, min `1`): Target match cycle. When omitted and the requested innings differs from the active innings, resolves to the most recent prior cycle for that innings.

**Grounding & Caching Rules:**
- Reads actual persisted balls strictly matching `(match_id, cycle, innings)` and computes all team, batter, bowler, and highest-over statistics deterministically in Python.
- Returns `200 OK` with `status: "empty"` (`0` deliveries) or `status: "insufficient_data"` (`1..2` deliveries) and `highlights: []` without calling Gemini or manufacturing highlights.
- When `deliveries_count >= 3`, asks Gemini for **exactly 3** concise highlights and strictly validates output (exact count, distinct highlights, no invented numbers/players/events, no shot types/weather/fielding/partnership fabrications).
- Validated summaries are cached in MongoDB `innings_summaries` uniquely keyed by `(match_id, cycle, innings)` and automatically recomputed when `grounded_on_seq`, `deliveries_count`, or `innings_complete` changes.
- Concurrent requests for the same innings serialize behind a per-`(match_id, cycle, innings)` lock so Gemini is called at most once. Generation never acquires `MatchService` locks and never blocks live scoring or broadcasts.

**Response `200 OK` (`status: "ready"`):**
```json
{
  "match_id": "demo",
  "cycle": 1,
  "innings": 1,
  "status": "ready",
  "innings_complete": false,
  "batting_team": { "code": "IND", "name": "India" },
  "bowling_team": { "code": "AUS", "name": "Australia" },
  "highlights": [
    "India reached 42/1 in 5.0 overs at a run rate of 8.40.",
    "R. Sharma top-scored with 24 runs off 16 balls including 3 fours.",
    "M. Starc bowled R. Sharma in over 4 (3.2)."
  ],
  "stats": {
    "runs": 42,
    "wickets": 1,
    "overs_display": "5.0",
    "run_rate": 8.4,
    "fours": 4,
    "sixes": 1,
    "extras": 2,
    "deliveries_count": 31,
    "top_batter": {
      "batter": "R. Sharma",
      "runs": 24,
      "balls_faced": 16,
      "fours": 3,
      "sixes": 0,
      "dismissed": true
    },
    "best_bowler": {
      "bowler": "M. Starc",
      "runs_conceded": 14,
      "wickets": 1,
      "overs_display": "2.0"
    },
    "highest_over": {
      "over": 2,
      "runs": 14,
      "wickets": 0,
      "legal_balls": 6
    }
  },
  "grounded_on_seq": 31,
  "deliveries_count": 31,
  "model": "gemini-3.5-flash-lite",
  "cached": false,
  "message": null,
  "generated_at": "2026-12-24T07:45:00Z"
}
```

**Response `200 OK` (`status: "empty"` / `"insufficient_data"`):** returns `highlights: []` and a clear explanatory `message`.

**Errors:** `404` match not found (`MATCH_NOT_FOUND`), `422` invalid query parameters (`VALIDATION_ERROR`), `503` AI provider unavailable/timed out/rejected output (`INNINGS_SUMMARY_UNAVAILABLE` — never leaks prompts, credentials, or raw provider errors).

---

## 11. `POST /api/matches/{id}/simulate`

**Auth:** Required (**`admin` role only**)

Allows admins to inject a deterministic or random delivery immediately (useful for live judging, tests, and demonstrating reconnect/scoring/commentary).

**Request Body** (all fields optional; omitting fields or sending `{}` generates a random realistic delivery):
```json
{
  "event_type": "six",
  "runs_batter": 6,
  "runs_extra": 0,
  "extra_type": null,
  "is_wicket": false,
  "wicket_kind": null,
  "batter": "V. Kohli",
  "bowler": "M. Starc",
  "description": "Launched high over long-on for a massive six!"
}
```

**Response `201 Created`:**
```json
{
  "match_id": "demo",
  "ball": {
    "seq": 15,
    "cycle": 1,
    "over": 3,
    "ball_in_over": 3,
    "over_ball_label": "2.3",
    "is_legal": true,
    "event_type": "six",
    "runs_total": 6,
    "is_wicket": false,
    "scoreboard_snapshot": {
      "runs": 28,
      "wickets": 1,
      "legal_balls": 15,
      "overs_display": "2.3",
      "run_rate": 11.2
    },
    "commentary": null,
    "commentary_status": "pending",
    "source": "admin_manual",
    "created_at": "2026-12-21T10:36:10Z"
  }
}
```

**Errors:** `401` unauthenticated, **`403`** authenticated as `fan`, `404` match not found, `422` invalid event combination.

---

> **Phase 3 Implementation Notes:**
> - `matches` responses also include `innings` (`1` or `2`), `scoreboard.runs_batter`, `scoreboard.extras_breakdown` (`wides`, `no_balls`, `byes`, `leg_byes`), and `scoreboard.delivery_attempt_in_over`.
> - `balls` responses include `match_id`, `innings`, and `scoreboard_snapshot` (`runs`, `runs_batter`, `wickets`, `legal_balls`, `overs_display`, `run_rate`, `extras`, `current_over`).
> - `POST /api/matches/{id}/simulate` uses `extra="forbid"` (rejecting unexpected fields such as `role` or `seq` with HTTP `422`) and includes `cycle_reset: bool` in the `201 Created` response.
> - Supported `event_type` values match `DATABASE_SCHEMA.md`: `dot`, `run`, `four`, `six`, `wicket`, `wide`, `no_ball`, `bye`, `leg_bye` (penalty runs are not currently in the schema).

## Note on Competition Problem Statement Alignment

Before implementing Phase 2/3/4 modules, if the official competition problem statement specifies any exact field aliases (e.g., `token` vs `access_token`, `message` vs `text`, or specific prediction market names), we will reconcile those field names in Pydantic schemas while keeping all 11 endpoint URLs and HTTP status codes identical.
