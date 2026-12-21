# Krikbuzz Live

Real-time cricket match centre with AI commentary, grounded match Q&A, over-based predictions, live leaderboard, and moderated fan chat.

> **Status:** Phase 2 complete (Backend Core, MongoDB indexes, Argon2id + HS256 JWT Auth & RBAC). Phase 3+ modules are not yet implemented.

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
