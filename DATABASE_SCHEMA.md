# Krikbuzz Live — Database Schema (`DATABASE_SCHEMA.md`)

Database: **MongoDB** (default database name: `krikbuzz_live`)  
Driver: **Motor** (async Python driver for MongoDB)

---

## 1. Entity-Relationship Overview

```mermaid
erDiagram
    USERS ||--o{ PREDICTIONS : places
    USERS ||--o{ LEADERBOARD : ranks_on
    USERS ||--o{ CHAT_MESSAGES : sends
    MATCHES ||--o{ BALLS : contains
    MATCHES ||--o{ PREDICTIONS : accepts
    MATCHES ||--o{ LEADERBOARD : tracks
    MATCHES ||--o{ CHAT_MESSAGES : hosts

    USERS {
        ObjectId _id PK
        string email UK
        string username
        string password_hash
        string role
        datetime created_at
    }

    MATCHES {
        string _id PK
        string title
        string status
        object teams
        int cycle
        int last_seq
        object scoreboard
        datetime updated_at
    }

    BALLS {
        ObjectId _id PK
        string match_id FK
        int seq UK
        int cycle
        int over
        int ball_in_over
        int delivery_attempt
        bool is_legal
        string event_type
        int runs_total
        bool is_wicket
        string commentary
        string commentary_status
        datetime created_at
    }

    PREDICTIONS {
        ObjectId _id PK
        string match_id FK
        int cycle
        int over
        string user_id FK
        string runs_bucket
        bool wicket_in_over
        string status
        int points_awarded
        datetime created_at
    }

    LEADERBOARD {
        ObjectId _id PK
        string match_id FK
        string user_id FK
        string username
        int total_points
        int correct_predictions
        int total_predictions
        datetime updated_at
    }

    CHAT_MESSAGES {
        ObjectId _id PK
        string match_id FK
        string user_id FK
        string username
        string text
        string moderation_source
        datetime created_at
    }
```

---

## 2. Collection Definitions

### 2.1 `users`

Stores registered accounts and server-enforced roles.

```json
{
  "_id": "ObjectId('...')",
  "email": "fan@example.com",
  "email_normalized": "fan@example.com",
  "username": "CricketFan07",
  "password_hash": "$argon2id$v=19$m=65536,t=3,p=4$...",
  "role": "fan",
  "created_at": "2026-12-21T10:30:00Z",
  "updated_at": "2026-12-21T10:30:00Z"
}
```

| Field | Type | Constraints / Notes |
|---|---|---|
| `_id` | `ObjectId` | Primary key |
| `email` | `string` | Original trimmed email |
| `email_normalized` | `string` | Lowercased; **unique index** |
| `username` | `string` | 3–30 chars, trimmed |
| `password_hash` | `string` | Argon2id hash (never returned in API responses) |
| `role` | `string` | Enum: `"fan"` \| `"admin"`; signup always sets `"fan"` |
| `created_at` | `datetime` | UTC |
| `updated_at` | `datetime` | UTC |

**Indexes:**
- `{ email_normalized: 1 }` — `unique: true`

---

### 2.2 `matches`

Stores match metadata, the atomic sequence counter (`last_seq`), active simulation cycle, and materialized scoreboard state. Using `matches.last_seq` with atomic `find_one_and_update` avoids drift between a separate counters collection and match state.

```json
{
  "_id": "demo",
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
  "created_at": "2026-12-21T10:00:00Z",
  "updated_at": "2026-12-21T10:35:12Z"
}
```

| Field | Type | Notes |
|---|---|---|
| `_id` | `string` | Human-readable match ID (e.g., `"demo"`) |
| `status` | `string` | `"scheduled"` \| `"live"` \| `"completed"` |
| `cycle` | `int` | Increments when demo match restarts a new 20-over loop (`>= 1`) |
| `last_seq` | `int` | Strictly monotonically increasing across the entire match lifetime (never resets on cycle rollover) |
| `scoreboard.legal_balls` | `int` | Count of legal deliveries in the current cycle (`0..120`) |
| `scoreboard.overs_display` | `string` | `"{legal_balls // 6}.{legal_balls % 6}"` |
| `scoreboard.run_rate` | `float` | `round(runs / (legal_balls / 6), 2)` if `legal_balls > 0` else `0.0` |
| `scoreboard.current_over` | `int` | 1-indexed over currently active (`(legal_balls // 6) + 1`) |

**Indexes:**
- Primary `_id` index
- `{ status: 1, updated_at: -1 }`

---

### 2.3 `balls`

Append-only persistent ball-by-ball log. Strictly ordered by `(match_id, seq)`.

```json
{
  "_id": "ObjectId('...')",
  "match_id": "demo",
  "seq": 14,
  "cycle": 1,
  "over": 3,
  "ball_in_over": 2,
  "delivery_attempt": 2,
  "over_ball_label": "2.2",
  "is_legal": true,
  "event_type": "run",
  "runs_batter": 1,
  "runs_extra": 0,
  "runs_total": 1,
  "extra_type": null,
  "is_wicket": false,
  "wicket_kind": null,
  "batter": "V. Kohli",
  "bowler": "M. Starc",
  "description": "Pushed into the mid-off gap for a quick single.",
  "scoreboard_snapshot": {
    "runs": 22,
    "wickets": 1,
    "legal_balls": 14,
    "overs_display": "2.2",
    "run_rate": 9.43
  },
  "commentary": "Smart rotation from Kohli — keeps the board ticking against Starc's hard length.",
  "commentary_status": "ready",
  "commentary_source": "gemini",
  "commentary_generated_at": "2026-12-21T10:35:14Z",
  "source": "simulator",
  "created_at": "2026-12-21T10:35:12Z"
}
```

| Field | Type | Constraints / Notes |
|---|---|---|
| `match_id` | `string` | References `matches._id` |
| `seq` | `int` | Strictly increasing (`1, 2, 3, ...`) per match |
| `cycle` | `int` | Matches the innings cycle when bowled |
| `over` | `int` | 1-indexed over (`1..20`) |
| `ball_in_over` | `int` | `1..6` for legal balls; for extras, holds the legal ball slot being attempted |
| `delivery_attempt` | `int` | Total deliveries (including wides/no-balls) bowled in this over |
| `over_ball_label` | `string` | Human display string, e.g., `"2.2"` or `"2.2 (WD)"` |
| `is_legal` | `bool` | `false` for `wide` and `no_ball`; `true` otherwise |
| `event_type` | `string` | `"dot"` \| `"run"` \| `"four"` \| `"six"` \| `"wicket"` \| `"wide"` \| `"no_ball"` \| `"bye"` \| `"leg_bye"` |
| `runs_total` | `int` | `runs_batter + runs_extra` |
| `scoreboard_snapshot` | `object` | Exact cumulative scoreboard *after* this delivery (makes replay self-contained) |
| `commentary_status` | `string` | `"pending"` \| `"generated"` \| `"failed"` (legacy `"ready"` / `"fallback"` still accepted on read) |
| `commentary_source` | `string` | `null` \| `"gemini"` |
| `commentary_generated_at` | `datetime` \| `null` | UTC timestamp when commentary was generated/attempted |
| `source` | `string` | `"simulator"` \| `"admin_manual"` |

**Indexes:**
- `{ match_id: 1, seq: 1 }` — **`unique: true`** (`uq_balls_match_seq`)
- `{ match_id: 1, cycle: 1, over: 1, seq: 1 }` — (`idx_balls_match_cycle_over_seq`)
- `{ match_id: 1, created_at: -1 }` — (`idx_balls_match_created`)
- `{ match_id: 1, commentary_status: 1, seq: 1 }` — (`idx_balls_match_commentary_status`, recovery & history lookups)

---

### 2.4 `predictions`

Stores one prediction per user per `(match_id, cycle, innings, over)`.

```json
{
  "_id": "ObjectId('...')",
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
```

| Field | Type | Constraints / Notes |
|---|---|---|
| `innings` | `int` | Active match innings (`1` or `2`) |
| `over` | `int` | 1-indexed over (`1..max_overs`) matching `matches.scoreboard.current_over` |
| `bucket` | `string` | Ordered, non-overlapping enum: `"0-5"` \| `"6-10"` \| `"11+"` |
| `status` | `string` | `"pending"` \| `"scored"` \| `"void"` |
| `actual_runs` | `int` \| `null` | Total runs in the over across ALL deliveries (including wides, no-balls, byes, leg-byes) |
| `actual_bucket` | `string` \| `null` | Bucket matching `actual_runs` |
| `result` | `string` \| `null` | `"exact"` \| `"partial"` \| `"miss"` |
| `points` | `int` | Exact bucket: **`10`**, adjacent bucket: **`3`**, incorrect bucket: **`0`** |

**Locking & Idempotency Rules:**
- Prediction for `(cycle, innings, over)` is accepted **only** before the first delivery attempt of that over: `over > current_over`, OR (`over == current_over` and `scoreboard.delivery_attempt_in_over == 0` and no ball document exists in `balls` for `(match_id, cycle, innings, over)`). Any wide or no-ball immediately locks the over.
- Checked under the shared per-match `asyncio.Lock` and inside a MongoDB ACID transaction (on replica sets / Atlas).
- Scoring runs atomically inside the same `record_ball` transaction when the 6th legal ball completes an over **or** when an innings ends on a final partial over. Unstarted future overs in an ended innings transition to `status: "void"`, `points: 0`.
- Conditional state transition `status: "pending" -> "scored"` ensures retries, duplicate events, and startup reconciliation never award points twice.

**Indexes:**
- `{ match_id: 1, cycle: 1, innings: 1, over: 1, user_id: 1 }` — **`unique: true`** (`uq_predictions_match_cycle_innings_over_user`)
- `{ match_id: 1, cycle: 1, innings: 1, over: 1, status: 1 }` — (`idx_predictions_settlement_v2`)
- `{ match_id: 1, user_id: 1, created_at: -1 }` — (`idx_predictions_user_history`)

> Note: Existing pre-Phase 4 databases may still carry earlier Phase 2 index names (`uq_predictions_match_cycle_over_user`, `idx_predictions_settlement`, `idx_leaderboard_ranking`). Phase 4 uses distinct `_v2` / `innings` index names so startup index creation succeeds without `IndexOptionsConflict`.

---

### 2.5 `leaderboard`

Materialized **cumulative per-match** rankings across repeated simulator cycles, updated atomically in the same transaction as prediction settlement. (Individual predictions stay strictly isolated by `(match_id, cycle, innings, over, user_id)`.)

```json
{
  "_id": "ObjectId('...')",
  "match_id": "demo",
  "user_id": "67668...",
  "display_name": "CricketFan07",
  "total_points": 33,
  "correct_predictions": 3,
  "partial_predictions": 1,
  "total_predictions": 5,
  "updated_at": "2026-12-21T10:42:00Z"
}
```

**Deterministic tie-breaking order for `GET /api/matches/{id}/leaderboard`:**
1. `total_points` DESC
2. `correct_predictions` DESC
3. `partial_predictions` DESC
4. `total_predictions` ASC (fewer attempts wins tie)
5. `updated_at` ASC (earlier achiever ranks higher)
6. `display_name` ASC, `user_id` ASC

**Indexes:**
- `{ match_id: 1, user_id: 1 }` — **`unique: true`** (`uq_leaderboard_match_user`)
- `{ match_id: 1, total_points: -1, correct_predictions: -1, partial_predictions: -1, total_predictions: 1, updated_at: 1 }` — (`idx_leaderboard_ranking_v2`)

---

### 2.6 `chat_messages`

Persisted **approved** fan/admin chat messages only. Blocked (HTTP `422`) and moderation-unavailable (HTTP `503`) messages are never inserted here.

```json
{
  "_id": "ObjectId('...')",
  "match_id": "demo",
  "user_id": "67668...",
  "display_name": "CricketFan07",
  "text": "What a cover drive from Kohli!",
  "moderation_source": "gemini",
  "created_at": "2026-12-21T10:36:01Z"
}
```

| Field | Type | Notes |
|---|---|---|
| `text` | `string` | Trimmed, non-empty, `1..300` chars |
| `display_name` | `string` | Public sender display name (no email, password hash, JWT, or role) |
| `moderation_source` | `string` | Provider identifier (e.g., `"gemini"`) |

**Indexes:**
- `{ match_id: 1, created_at: -1 }` — (`idx_chat_match_created`)
- `{ match_id: 1, user_id: 1, created_at: -1 }` — (`idx_chat_match_user_created`)

### 2.7 `chat_rate_limits`

Stores the per-`(match_id, user_id)` rolling **10-second** window of accepted message timestamps (`max 5`). Updated atomically inside the same MongoDB ACID transaction as `chat_messages.insert_one` (on replica sets / Atlas).

```json
{
  "_id": "demo:67668...",
  "match_id": "demo",
  "user_id": "67668...",
  "timestamps": ["2026-12-21T10:36:01Z"],
  "updated_at": "2026-12-21T10:36:01Z"
}
```

---

## 3. Data Integrity & Atomicity Strategy

1. **Sequence Allocation (`balls` + `matches`)**:
   - Single-document atomic update on `matches`:
     ```python
     match = await db.matches.find_one_and_update(
         {"_id": match_id},
         {"$inc": {"last_seq": 1}, "$set": {"updated_at": now}},
         return_document=ReturnDocument.AFTER,
     )
     ```
   - `seq = match["last_seq"]`. Insert into `balls` with unique index `{ match_id: 1, seq: 1 }`.
   - Note: For a single-process simulator + occasional admin manual ball, serialize per-match ball ingestion with an in-process `asyncio.Lock` per `match_id` so `scoreboard` calculation and `last_seq` increment always move in lockstep without needing a multi-document transaction (works identically on standalone local MongoDB and Atlas!).
2. **Demo Cycle Rollover**:
   - When `legal_balls == 120` (20 overs) or `wickets == 10`, increment `cycle`, reset scoreboard counters to `0`, and keep `last_seq` incrementing.
   - Any unsettled predictions from the ended cycle (e.g., all-out before over 20) are marked `status: "void"`.
3. **Leaderboard Consistency**:
   - After flipping each prediction atomically (`find_one_and_update` matching `status: "pending"`), upsert into `leaderboard` with `$inc`. Only the winning caller that flipped `"pending" -> "scored"` updates the leaderboard.
