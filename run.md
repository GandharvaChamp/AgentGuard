# AgentGuard — Step-by-Step Run Guide

This guide explains how to start and use the complete **AgentGuard** application (PostgreSQL, FastAPI Backend, React Dashboard, and Procurement Agent).

---

## 1. Prerequisites

Make sure you have installed:
- **Python 3.11+**
- **Node.js 20+** and **npm**
- **Docker Desktop** *(recommended)* **OR** a local **PostgreSQL 16** installation

---

## 2. Environment Setup

### A. Root `.env` (Backend & Agent)
1. If `.env` does not exist at the repository root, copy `.env.example`:
   ```powershell
   Copy-Item .env.example .env
   ```
2. Open `.env` and make sure `GROQ_API_KEY` is set if you plan to use the Procurement Agent.
   - Leave `ADMIN_API_KEY` as `dev-admin-key-change-me-00000000` for local dev (or set your own).

### B. Frontend `frontend/.env`
Copy `frontend/.env.example` to `frontend/.env`:
```powershell
Copy-Item frontend\.env.example frontend\.env
```
> **Note:** Never put `ADMIN_API_KEY`, `ASSURANCE_KEY`, `GROQ_API_KEY`, or `DATABASE_URL` in `frontend/.env`.

---

## 3. Start the Database & Core Backend (`http://localhost:8000`)

Choose **either** Option A (Docker) **or** Option B (Local Python + Local Postgres).

### Option A — Docker Compose (Recommended)
From the repository root (`AgentGuard/`):
```powershell
docker compose up --build
```
This automatically:
1. Starts PostgreSQL on port `5432`
2. Runs `alembic upgrade heads` (creates both core backend and assurance tables)
3. Starts the FastAPI backend on `http://localhost:8000`
4. Starts Prism mock server on `http://localhost:4010`

Wait until you see `Uvicorn running on http://0.0.0.0:8000` in the terminal.

### Option B — Local (Without Docker)
1. Ensure PostgreSQL is running and has a database matching `DATABASE_URL` in `.env` (default: `postgresql+psycopg://agentguard:agentguard@localhost:5432/agentguard`).
2. Install Python dependencies (from `AgentGuard/`):
   ```powershell
   pip install -r requirements.txt
   pip install -r backend/requirements.txt
   ```
3. Run database migrations and start the backend:
   ```powershell
   cd backend
   alembic upgrade heads
   uvicorn main:app --host 0.0.0.0 --port 8000 --reload
   ```

Verify the backend is healthy by opening `http://localhost:8000/health` in your browser (should show `{"status":"ok"}`).

---

## 4. Start the Frontend Dashboard (`http://localhost:5173`)

Open a **new terminal** and run:
```powershell
cd frontend
npm install
npm run dev
```
Open **`http://localhost:5173`** in your browser.

### Connect the Dashboard to the Backend
1. In the top-right corner of the dashboard, click **Configure API Keys**.
2. Enter your `ADMIN_API_KEY` (from `.env`, default `dev-admin-key-change-me-00000000`).
3. Click **Save for Session**.
   - The Overview, Agents, Policies, Approvals, Assurance, and Audit pages will now load live data from the backend.

---

## 5. Set Up & Start the Procurement Agent (`http://localhost:8001`)

The Procurement Agent (`agent_demo/server.py`) is an AI agent that searches the product catalogue and submits payment requests through the AgentGuard gateway.

1. **Register an Agent:**
   - Go to `http://localhost:5173/agents` and click **Register Agent**.
   - Enter a name (e.g., `procurement-agent`) and submit.
   - Copy the **Agent ID** and one-time **API Key** shown in the popup.

2. **Create & Assign a Policy:**
   - Go to `http://localhost:5173/policies` and click **New Policy**.
   - Enter a name (e.g., `procurement-policy`) and click **Create Policy** (the default rules allow `product_search` and `payment` with an approval threshold of ₹50,000 and hard cap of ₹1,00,000).
   - Go back to `http://localhost:5173/agents`, click **Policy** next to your agent, and assign `procurement-policy`.

3. **Add Agent Credentials to Root `.env`:**
   Open `.env` in `AgentGuard/` and set:
   ```env
   AGENTGUARD_BASE_URL=http://localhost:8000
   AGENTGUARD_AGENT_ID=<your-agent-id>
   AGENTGUARD_API_KEY=<your-agent-api-key>
   GROQ_API_KEY=<your-groq-api-key>
   ```

4. **Start the Procurement Agent Service:**
   Open a **new terminal** in `AgentGuard/` and run:
   ```powershell
   uvicorn agent_demo.server:app --host 0.0.0.0 --port 8001 --reload
   ```

5. **Use it in the Dashboard:**
   - Open `http://localhost:5173/agent`.
   - Enter a request such as `"I need a laptop under ₹70,000 with 16GB RAM"` and click **Search & Recommend**.
   - Click **Confirm Purchase & Execute via Gateway**.
   - If the gateway returns `REQUIRE_APPROVAL`, go to `/approvals` to approve it, then return to `/agent` and click **Verify Grant & Resume Payment**.

---

## 6. Quick Reference — Service URLs

| Service | URL |
|---|---|
| Frontend Dashboard | `http://localhost:5173` |
| Backend API & Swagger Docs | `http://localhost:8000/docs` |
| Backend Health / Readiness | `http://localhost:8000/health` · `http://localhost:8000/ready` |
| Procurement Agent Health | `http://localhost:8001/agent/health` |

---

## 7. Stopping the Application

- Press `Ctrl + C` in each terminal running `uvicorn` or `npm run dev`.
- If using Docker Compose:
  ```powershell
  docker compose down
  ```
  *(Add `-v` only if you want to wipe the PostgreSQL volume.)*
