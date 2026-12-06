# AgentGuard

Unified trust infrastructure for autonomous AI agents: define what agents can do, test those permissions before deployment, and enforce the same policies during runtime.

---

## Architecture

- **Core Backend (`backend/`):** FastAPI control plane & runtime authorization gateway (`/auth/token`, `/gateway/execute`, `/agents`, `/policies`, `/delegate`, `/approvals`, `/payments`, `/transactions`, `/audit/events`) backed by PostgreSQL and SQLAlchemy/Alembic.
- **Python SDK (`sdk/`):** Sync (`AgentGuard`) and async (`AsyncAgentGuard`) clients enforcing fail-closed execution and idempotent approval continuation.
- **Assurance Engine & API (`assurance/`):** Deterministic security scenario runner, sanitized evidence persistence, audit failure adapter, and read-only `/assurance/*` endpoints mounted into the backend.
- **Procurement Agent (`agent_demo/`):** LangGraph + Groq purchasing workflow using the Python SDK and deterministic catalogue ranking, exposed to the dashboard via `agent_demo/server.py`.
- **Frontend Dashboard (`frontend/`):** React + Vite + TypeScript + Tailwind CSS security console.

---

## 1. Prerequisites

- Python 3.11+
- Node.js 20+ and npm 10+
- PostgreSQL 16 (local installation or Docker)

---

## 2. Environment Setup

1. Copy `.env.example` to `.env` at the repository root (if not already present) and fill in your credentials (`GROQ_API_KEY`, `AGENTGUARD_AGENT_ID`, `AGENTGUARD_API_KEY`, and control-plane keys):

```powershell
Copy-Item .env.example .env
```

2. Copy `frontend/.env.example` to `frontend/.env`:

```powershell
Copy-Item frontend\.env.example frontend\.env
```

> **Security note:** Never place `ADMIN_API_KEY`, `ASSURANCE_KEY`, `INTERNAL_SERVICE_KEY`, `TOKEN_SECRET`, `DATABASE_URL`, or `GROQ_API_KEY` in `frontend/.env`.

---

## 3. PostgreSQL & Database Migrations

Ensure PostgreSQL is running and matches `DATABASE_URL` (default: `postgresql+psycopg://agentguard:agentguard@localhost:5432/agentguard`).

Install Python dependencies and run Alembic migrations (applies both core backend and assurance tables):

```powershell
pip install -r requirements.txt
pip install -r backend/requirements.txt
cd backend
alembic upgrade heads
cd ..
```

---

## 4. Running the Application Locally

### A. Core Backend (Port `8000`)

```powershell
cd backend
uvicorn main:app --host 0.0.0.0 --port 8000 --reload
```

### B. Procurement Agent Service (Port `8001`)

Register an agent in the dashboard (or via `POST /agents`), assign a policy to it, and set `AGENTGUARD_AGENT_ID`, `AGENTGUARD_API_KEY`, and `GROQ_API_KEY` in `.env`. Then start the agent runner service:

```powershell
uvicorn agent_demo.server:app --host 0.0.0.0 --port 8001 --reload
```

### C. Frontend Dashboard (Port `5173`)

```powershell
cd frontend
npm install
npm run dev
```

---

## 5. Docker Compose Startup (PostgreSQL + Migrations + Backend + Prism)

```powershell
docker compose up --build
```

Services started by `docker-compose.yml`:
- `db`: PostgreSQL 16 on `:5432`
- `migrate`: Runs `alembic upgrade heads` before backend startup
- `backend`: FastAPI backend on `:8000`
- `prism`: OpenAPI mock server on `:4010`

Start the frontend (`cd frontend && npm run dev`) and optional Procurement Agent service (`uvicorn agent_demo.server:app --port 8001`) locally against `http://localhost:8000`.

---

## 6. Application URLs

- **Frontend Dashboard:** `http://localhost:5173`
- **Backend API & OpenAPI Docs:** `http://localhost:8000/docs`
- **Backend Health / Readiness:** `http://localhost:8000/health` and `http://localhost:8000/ready`
- **Procurement Agent Service:** `http://localhost:8001/agent/health`

---

## 7. Required Environment Variables

| Variable | Scope | Description |
|---|---|---|
| `DATABASE_URL` | Backend | PostgreSQL SQLAlchemy connection string |
| `ADMIN_API_KEY` | Backend | `X-Admin-Key` credential for control-plane operations |
| `ASSURANCE_KEY` | Backend / Assurance | `X-Assurance-Key` credential for audit/assurance reads |
| `INTERNAL_SERVICE_KEY` | Backend | `X-Internal-Service-Key` for `/payments` |
| `TOKEN_SECRET` | Backend | HS256 signing secret for agent JWTs |
| `CORS_ORIGINS` | Backend / Agent | Allowed browser origins (default `http://localhost:5173,http://localhost:3000`) |
| `AGENTGUARD_BASE_URL` | Agent / SDK | Gateway base URL (`http://localhost:8000`) |
| `AGENTGUARD_AGENT_ID` | Agent / SDK | Registered agent ID for Procurement Agent |
| `AGENTGUARD_API_KEY` | Agent / SDK | Agent API key for Procurement Agent |
| `GROQ_API_KEY` | Agent / Assurance | Groq LLM API key |
| `VITE_API_BASE_URL` | Frontend | Public backend URL (`http://localhost:8000`) |
| `VITE_AGENT_API_URL` | Frontend | Public Procurement Agent service URL (`http://localhost:8001`) |
