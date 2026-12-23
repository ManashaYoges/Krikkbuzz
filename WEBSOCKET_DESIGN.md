# Krikbuzz Live — WebSocket & Reconnection Design (`WEBSOCKET_DESIGN.md`)

Endpoint: **`WS /ws?matchId={id}&since={seq}`**  
Protocol: Native FastAPI WebSockets (JSON UTF-8 text frames)

---

## 1. Query Parameters & Handshake

| Param | Required | Default | Description |
|---|---|---|---|
| `matchId` | Yes | — | Target match identifier (e.g., `demo`). Closes with `1008` if missing or `4404` if match not found. |
| `since` | No | `0` | Highest `seq` the client has already processed. Server replays every ball with `seq > since`. |

**Post-Connect Authentication (No Query Tokens):**
- Passing `token` or `access_token` in the query string is forbidden and rejected with close code `1008`.
- Immediately after connecting, the client must send `{ "type": "auth", "token": "<jwt>" }` within `WS_AUTH_TIMEOUT_SECONDS` (default `5s`).
- The server verifies the HS256 JWT **and** confirms the user exists in MongoDB before registering the socket in any room or sending any replayed/live events. Invalid, expired, missing, or timed-out auth closes with `4401`.

**Close Codes:**
- `1000`: Normal closure
- `1008`: Policy violation / invalid query parameters / forbidden query token
- `4401`: Authentication required, invalid, expired, timed out, or user not found
- `4404`: Match not found
- `4408`: Heartbeat timeout (client stopped responding to pings)

---

## 2. Standard Event Envelope

Every server-to-client frame uses the same top-level envelope:

```json
{
  "type": "ball",
  "match_id": "demo",
  "seq": 15,
  "replayed": false,
  "timestamp": "2026-12-21T10:36:10Z",
  "data": { ... }
}
```

### Event Types

| `type` | `seq` field | Description |
|---|---|---|
| `sync_start` | latest DB `seq` | Signals start of catch-up replay and includes current scoreboard snapshot + recent chat count. |
| `ball` | ball's `seq` | Newly persisted (or replayed) delivery + `scoreboard_snapshot` + `commentary_status`. |
| `replay_complete` | highest replayed `seq` | Marks transition from catch-up replay into live stream. |
| `commentary_update` | target ball's `seq` | Asynchronous Gemini commentary (or fallback) ready for an existing ball. |
| `chat_message` | `null` | Approved fan chat message (never sent for 422-blocked messages). |
| `prediction_settled` | `null` | Summary of an over that finished scoring (`cycle`, `over`, `actual_runs`, `actual_wicket`, `scored_count`). |
| `leaderboard_update` | `null` | Updated top leaderboard entries after over settlement. |
| `match_cycle_reset` | new ball's `seq` | Emitted when the continuous `demo` match starts a new 20-over cycle (monotonic `seq` continues!). |
| `ping` | `null` | Server heartbeat every 25 seconds. |
| `error` | `null` | Non-fatal server notice (e.g., `resync_required` if gap > 500 balls). |

### Client-to-Server Messages

Keep client-to-server frames minimal (chat & predictions use REST for clean HTTP status codes `422` / `429` / `401` / `409`):

```json
{ "type": "pong" }
```

---

## 3. Zero-Gap, Zero-Duplicate Replay Algorithm

A classic WebSocket bug occurs when a server queries MongoDB (`seq > since`), sends missed balls, *and then* registers the socket in the live room: any ball written between the DB query and room registration is **silently lost**.

We prevent this with a **register-first, buffer-during-replay** state machine:

```mermaid
sequenceDiagram
    participant C as Client (lastSeq = 12)
    participant WS as /ws Handler
    participant CM as ConnectionManager
    participant DB as MongoDB

    C->>WS: Connect /ws?matchId=demo&since=12
    WS->>CM: register(socket, mode="replaying", buffer=[])
    Note over CM: Any live broadcast while mode=="replaying"<br/>is appended to socket.buffer (never dropped)
    WS->>DB: Query match snapshot + balls (seq > 12, sort asc, limit 500)
    DB-->>WS: latest_seq=14, balls=[13, 14]
    WS->>C: sync_start (latest_seq=14, scoreboard, resync_required=false)
    WS->>C: ball (seq=13, replayed=true)
    WS->>C: ball (seq=14, replayed=true)
    Note over CM: Suppose live ball seq=15 arrived during replay<br/>-> queued inside socket.buffer
    WS->>CM: flush_and_go_live(socket, last_sent_seq=14)
    Note over CM: Pop buffered events.<br/>Skip any 'ball' with seq <= 14 (dedup!).<br/>Send buffered seq=15 (replayed=false).<br/>Switch mode="live".
    CM->>C: ball (seq=15, replayed=false)
    CM->>C: replay_complete (seq=15)
    Note over C,CM: All future broadcasts stream directly in live mode
```

### Large Gap Handling
- If `latest_seq - since > 500`, the server sends:
  - `sync_start` with `resync_required: true`, authoritative `scoreboard`, and `oldest_replayed_seq`
  - Only the **most recent 500** balls (or client pages earlier history via `GET /api/matches/{id}/balls?since=...` if requested).
- Typical disconnects (seconds to minutes at 3s/ball) have far fewer than 500 missed balls, so **100% of missed deliveries replay inline** over the socket.

### Per-Client Ordering & Slow Consumer Protection
- Each connection sends via an `asyncio.Lock` or small outbound `asyncio.Queue` so replay frames and live frames never interleave.
- If a client stalls and its outbound queue exceeds 250 messages, close the socket gracefully with `1011`/custom retry code so one frozen browser tab cannot leak memory or block healthy fans. When that client reconnects with `since=lastSeq`, it replays cleanly.

---

## 4. Client Reconnection & Deduplication Strategy (`useMatchSocket.js`)

1. **Track `lastSeqRef.current`**: Updated atomically on every accepted `ball` event (`Math.max(prev, event.seq)`). Persist per match in `sessionStorage` so a tab refresh can also resume seamlessly (starting from `0` if empty).
2. **State machine**: `connecting` → `syncing` → `live` → `reconnecting` → `offline`.
3. **Exponential backoff with jitter**:
   - Formula: `delay = min(15000, 1000 * 2 ** attempt) + random(0, 500)` ms
   - Attempt sequence: ~1s, ~2s, ~4s, ~8s, ~15s (capped).
   - Resets `attempt = 0` upon receiving `replay_complete`.
4. **Client-side deduplication**:
   - Maintain a `Map<number, Ball>` keyed by `seq`.
   - Receiving an existing `seq` merges/updates only commentary fields (`commentary`, `commentary_status`) — never duplicates a feed card.
5. **Commentary updates for unreceived balls**:
   - If `commentary_update` arrives for a `seq` not currently in the client's window, ignore gracefully (no crash); when that ball is fetched later via REST or replay, it already holds the latest persisted commentary.
6. **Heartbeat**:
   - Client replies `{ "type": "pong" }` immediately on `{ "type": "ping" }`.
   - If no message (data or `ping`) arrives for 45 seconds, client proactively closes and triggers reconnect (catches silent half-open TCP drops on mobile networks).
7. **REST fallback**:
   - If WebSocket reconnect fails 3 consecutive times, trigger a background `GET /api/matches/{id}/balls?since={lastSeqRef.current}` poll every 5 seconds until WS recovers, updating the UI banner to indicate degraded polling mode.

---

## 5. Broadcast Event Flow Summary

| Trigger | DB Write First? | Broadcast Event(s) | Target Room |
|---|---|---|---|
| Ball persisted (simulator or `/simulate`) | Yes (`matches` + `balls`) | `ball` (and `match_cycle_reset` if rolled over) | `match_id` |
| Gemini commentary worker finishes | Yes (`balls.commentary`) | `commentary_update` | `match_id` |
| Over finishes (6th legal ball) | Yes (`predictions` + `leaderboard`) | `prediction_settled`, `leaderboard_update` | `match_id` |
| Chat message passes RL + moderation | Yes (`chat_messages`) | `chat_message` | `match_id` |
