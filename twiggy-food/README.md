# Twiggy Food

Twiggy Food is a local food ordering demo with a React and TypeScript web app, a FastAPI backend, a PostgreSQL database, and an optional AI assistant called Genie. Customers can browse restaurants and menus, manage a cart, review an order before placing it, and track or cancel orders.

The project also exposes its authenticated features as MCP tools. Genie can use the restaurant search tool to find options; customers still use the app's explicit cart and checkout controls to order.

## What is in this repository

```text
backend/                    FastAPI service, database models, MCP server, importer
  app/                      API, security, persistence, Genie and order worker
  scripts/import_dataset.py Import the supplied restaurant and dish CSV files
  tests/                    Backend test suite
  compose.yaml              Local PostgreSQL service
  run.ps1                   Start the API with the backend virtual environment
dataset/twiggy_genie_v1/    Restaurant, dish and sample intent data
evaluation/                 Intent evaluation runner and saved results
frontend/                   React + TypeScript + Vite web application
```

## Requirements

- Windows PowerShell (the commands below use PowerShell)
- Python 3.11 or newer
- Node.js and npm
- Docker Desktop, for the PostgreSQL setup below

## Run the app locally

### 1. Configure the backend

From the repository root, create the backend environment file and Python virtual environment:

```powershell
if (-not (Test-Path backend/.env)) { Copy-Item backend/.env.example backend/.env }
py -3.11 -m venv backend/.venv
Set-Location backend
.\.venv\Scripts\python.exe -m pip install -e ".[dev]"
```

The example environment file has placeholder database and JWT values. They are for local development only. If you change `POSTGRES_PASSWORD`, update the password in `TWIGGY_DATABASE_URL` to match. Set `TWIGGY_JWT_SECRET` to a private value before using the app with real data. Keep `backend/.env` out of version control and do not place provider keys in source files or frontend settings.

Genie works with a deterministic search fallback when no AI provider key is configured. If you want provider-backed responses, set `AI_PROVIDER` and the corresponding `OPENAI_API_KEY` or `GEMINI_API_KEY` in your shell environment; do not commit those values. For example, in PowerShell:

```powershell
$env:AI_PROVIDER = "openai"
$env:OPENAI_API_KEY = "<your key>"
```

### 2. Start PostgreSQL

From the `backend/` directory opened in the previous step:

```powershell
docker compose up -d
```

PostgreSQL is published on `127.0.0.1:5433`. Docker keeps its data in the `twiggy_postgres_data` volume, so it persists across container restarts.

### 3. Import the catalog

Still in `backend/`, run:

```powershell
.\.venv\Scripts\python.exe -m scripts.import_dataset --restaurants ..\dataset\twiggy_genie_v1\restaurants.csv --dishes ..\dataset\twiggy_genie_v1\dishes.csv
```

The supplied dataset contains 120 restaurants and 3,000 dishes across Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, and Pune. Importing preserves the supplied restaurant and dish IDs.

### 4. Build the web app

Open another PowerShell window, go to the frontend folder, and build the static site:

```powershell
cd "D:\Fix\job prject\twiggy-food\frontend"
npm install
npm run build
```

The build is written to `frontend/dist`. The backend serves it together with the API, so the app and API use the same origin and port. No API key belongs in the frontend.

### 5. Start the app

In a PowerShell window, start the backend from `backend/`:

```powershell
cd "D:\Fix\job prject\twiggy-food\backend"
.\run.ps1
```

Open `http://127.0.0.1:8006` for the app. The API is on that same port; check `http://127.0.0.1:8006/health` and open `http://127.0.0.1:8006/docs` for API documentation. Keep this terminal running while you use the app. The service creates its SQLAlchemy tables on startup.

When you edit frontend code, run `npm run build` again to refresh `frontend/dist`, then restart the backend if it is already running.

## Main features

- Account registration, login, and profile preferences
- Restaurant search by city and filters, with menu browsing
- Cart management and order preview before placement
- Order history, tracking, and cancellation
- Genie chat backed by authenticated MCP restaurant search
- Eight authenticated MCP tools: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`

Checkout rechecks dietary preferences, Jain suitability, allergen data, and whether the restaurant is open. Order previews create a one-use confirmation snapshot that expires after ten minutes. Orders over the configured threshold require acknowledgements during preview and placement.

Delivery estimates use restaurant preparation time plus estimated travel time. If delivery coordinates are unavailable, the app uses a fixed travel estimate; it does not perform live routing or geocoding.

## API and MCP quick reference

FastAPI's interactive API documentation is available at `http://127.0.0.1:8006/docs` while the backend is running.

The MCP Streamable HTTP endpoint is `http://127.0.0.1:8006/mcp`. It requires an `Authorization: Bearer <token>` header. For local evaluation only, the API provides a helper endpoint that creates a fresh evaluation user and returns a token:

```powershell
$result = Invoke-RestMethod -Method Post `
  -Uri http://127.0.0.1:8006/api/eval/token `
  -ContentType "application/json" `
  -Body '{"diet":"veg","allergens":["peanuts"],"city":"Chennai","budget":500}'
$result.token
```

Use the returned token as a bearer token with the MCP endpoint. Do not use the evaluation-token endpoint as a production authentication method.

## Evaluation and development

Run the backend tests from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Run the supplied intent evaluation from `backend/` after starting the API:

```powershell
.\.venv\Scripts\python.exe ..\evaluation\run_evaluation.py --api http://127.0.0.1:8006 --limit 40
```

The runner writes its output to `evaluation/results.json`. It checks search and clarification behavior against the included intent fixtures; it does not complete multi-turn purchases or measure production quality. You can build the frontend from `frontend/` with:

```powershell
npm run build
```

An optional order-status simulator is available from `backend/`:

```powershell
.\.venv\Scripts\python.exe -m app.worker
```

Run it in a separate terminal during local development.

## Configuration reference

| Variable | Purpose |
| --- | --- |
| `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD` | Credentials used by the local Docker PostgreSQL service |
| `TWIGGY_DATABASE_URL` | SQLAlchemy database connection string |
| `TWIGGY_JWT_SECRET` | Secret used to sign login tokens |
| `TWIGGY_API_BASE_URL` | Backend base URL used by the MCP client; set to the backend port in use |
| `TWIGGY_CORS_ORIGINS` | Comma-separated allowed browser origins |
| `AI_PROVIDER` | `openai` or `gemini`; defaults to `openai` |
| `OPENAI_API_KEY`, `GEMINI_API_KEY` | Optional provider credentials; supply privately through the environment |
| `OPENAI_MODEL`, `GEMINI_MODEL` | Model names for the selected provider |

`backend/.env.example` documents the local settings. `backend/.env` is ignored by Git and should contain no credentials you intend to share. The one-port setup serves the built frontend and backend from port `8006`; `npm run dev` is optional and uses Vite's separate development port.

## Deploy to Render without Docker

Deploy the backend as a native Python web service and the frontend as a Static Site. Docker Compose is only for the optional local PostgreSQL setup above.

For the backend service, use root directory `twiggy-food/backend`, build command `pip install -r requirements.txt`, and start command `uvicorn app.main:app --host 0.0.0.0 --port $PORT`. Create a Render PostgreSQL database in the same region and set `TWIGGY_DATABASE_URL` to its Internal Database URL. The backend accepts either `TWIGGY_DATABASE_URL` or `DATABASE_URL` and automatically selects the installed Psycopg 3 driver for Render's `postgres://` and `postgresql://` URL schemes.

For the frontend Static Site, use root directory `twiggy-food/frontend`, build command `npm install && npm run build`, and publish directory `dist`. Set `VITE_API_URL` to the backend's public URL. On the backend, set `TWIGGY_CORS_ORIGINS` to the frontend's public URL. `TWIGGY_API_BASE_URL` can be set to the backend's public URL; if omitted on Render, the service uses Render's `RENDER_EXTERNAL_URL` value.

Keep database credentials, `TWIGGY_JWT_SECRET`, and provider API keys in Render environment settings, not in Git.

## Troubleshooting

If the backend reports `connection refused` on `127.0.0.1:5433`, PostgreSQL is not running or is not ready yet. Start Docker Desktop, run `docker compose up -d` from `backend/`, then check `docker compose ps` before starting the API again. If the browser shows an old page or the app is missing, run `npm run build` from `frontend/` and reload `http://127.0.0.1:8006`.
