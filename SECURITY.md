# Krikbuzz Live — Security & Production Hardening Guide

## 1. Authentication & Secret Hygiene

- **JWT Secret Rotation:** `JWT_SECRET_KEY` must be a CSPRNG string of at least 32 characters (recommended: `python -c "import secrets; print(secrets.token_urlsafe(48))"`). Rotating the key immediately invalidates all previously issued HS256 JWTs and forces fresh logins.
- **No `.env` in Git:** Only `.env.example` templates are committed. Secrets live exclusively in local `.env` files or deployment provider environment variables.
- **Fail-Closed Chat Moderation:** `MODERATION_FAIL_CLOSED` is strictly enforced as `true` in `Settings` and cannot be disabled.

## 2. WebSocket Security

- **No Query-String Tokens:** `WS /ws?matchId={id}&since={seq}` rejects URL `token` / `access_token` query parameters with close code `1008` so credentials never leak into browser history, proxy logs, or Uvicorn access logs.
- **Post-Connect Auth Handshake:** Immediately after accepting the WebSocket, the client must send:
  ```json
  { "type": "auth", "token": "<jwt>" }
  ```
  within `WS_AUTH_TIMEOUT_SECONDS` (default `5.0s`).
- **MongoDB User Verification:** The backend validates the HS256 JWT signature/expiry **and** confirms the user record still exists in MongoDB. Failures close with `4401` before the socket is ever registered in a match room or sent any replay/live data.
- **Zero-Gap Replay Preserved:** Register-first / buffer-during-replay begins immediately **after** authentication succeeds.

## 3. Log Redaction

`backend/app/core/logging.py` attaches `SensitiveDataFilter` to the root handlers as well as `uvicorn`, `uvicorn.error`, and `uvicorn.access`. It masks `Bearer` tokens, `Authorization` headers, `token=`/`access_token=` query parameters (including inside Uvicorn access log `record.args`), JWTs, and Gemini API keys.

## 4. Rate Limiting

- `POST /api/auth/signup`: 10 requests / 60s per IP (`AUTH_SIGNUP_RATE_LIMIT`, `AUTH_SIGNUP_WINDOW_SECONDS`)
- `POST /api/auth/login`: 15 requests / 60s per IP (`AUTH_LOGIN_RATE_LIMIT`, `AUTH_LOGIN_WINDOW_SECONDS`)
- `POST /api/matches/{id}/ask`: 10 requests / 60s per authenticated user (`ASK_RATE_LIMIT`, `ASK_RATE_WINDOW_SECONDS`)
- `POST /api/matches/{id}/chat`: 5 accepted messages / 10s rolling window per user per match (MongoDB-backed)

All rate-limited responses return HTTP `429` with a `Retry-After` header. Set `TRUST_PROXY_HEADERS=true` only when deployed behind a trusted reverse proxy.

## 5. Production CORS & CSP

When `APP_ENV=production`, backend startup rejects:
- Empty `CORS_ORIGINS`
- Any wildcard (`*`) origin
- Any `http://` (non-HTTPS) origin
- Any `localhost`, `127.0.0.1`, `0.0.0.0`, or `::1` origin

### Frontend Content Security Policy (HTTP Header)

Do not add a restrictive `script-src 'self'` `<meta>` tag directly into `index.html` while developing with Vite HMR; serve CSP as an HTTP response header in production (see [frontend/public/_headers](./frontend/public/_headers) for Cloudflare Pages / Netlify format).

Replace `https://YOUR-API-DOMAIN` and `wss://YOUR-API-DOMAIN` with the exact production backend URL:

```text
Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' https://YOUR-API-DOMAIN wss://YOUR-API-DOMAIN; manifest-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'
```

- **Note for Stage 5 (Voice):** `Permissions-Policy: microphone=(self)` keeps microphone access allowed only for the app's own origin when the user grants permission.
- **Vercel:** Copy these headers into `frontend/vercel.json` under `headers`.
- **Nginx:** Add matching `add_header ... always;` directives inside the HTTPS `server {}` block.
- **Local `localStorage` JWT risk mitigation:** React escapes all rendered text (no `dangerouslySetInnerHTML`/`innerHTML`), and the strict CSP blocks untrusted inline/external scripts.
