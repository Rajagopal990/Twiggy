# Twiggy Food — commerce API, MCP and Genie

A local-first React + FastAPI starter for the Twiggy specification. It uses the supplied dataset IDs, authenticated REST endpoints, an authenticated remote MCP Streamable HTTP endpoint, and Genie web chat that calls the MCP search tool.

## Project structure

- `backend/app/main.py`: FastAPI auth/profile, catalog, cart, checkout preview/place, tracking and Genie REST routes.
- `backend/app/mcp_server.py`: eight authenticated MCP tools mounted into the API at `/mcp`.
- `backend/app/mcp_schemas.py`: typed MCP inputs/outputs.
- `backend/app/models.py`, `database.py`, `security.py`: persistence, schemas and token/password helpers.
- `backend/scripts/import_dataset.py`: id-preserving restaurant/dish CSV importer.
- `frontend/`: responsive React + TypeScript + Vite application.
- `dataset/twiggy_genie_v1/`: source-provided JSON/CSV and 40 intent fixtures.

## Run locally (PowerShell)

1. Backend: `cd backend`; create a venv with `py -m venv .venv`; activate it with `.\.venv\Scripts\Activate.ps1`; install `pip install -e ".[dev]"`.
2. Copy `backend/.env.example` to `backend/.env` and set a local password. Choose `AI_PROVIDER=openai` with `OPENAI_API_KEY`, or `AI_PROVIDER=gemini` with `GEMINI_API_KEY`. Keep both keys in `backend/.env`; do not put them in the frontend or commit them. From `backend/`, start PostgreSQL in Docker with `docker compose up -d`; it listens only on `127.0.0.1:5433` and keeps its data in a Docker volume. The backend and importer read settings from `.env`.
3. Import the supplied catalog into PostgreSQL: `.\.venv\Scripts\python.exe -m scripts.import_dataset --restaurants ..\dataset\twiggy_genie_v1\restaurants.csv --dishes ..\dataset\twiggy_genie_v1\dishes.csv`. It includes Bengaluru, Chennai, Delhi, Hyderabad, Mumbai, and Pune.
4. From `backend/`, launch the API with `.\run.ps1`. If your terminal is already in `backend/app/`, run `..\run.ps1` instead. The script selects the backend virtual environment and sets the import directory, so the `app` package resolves correctly. It serves on `http://127.0.0.1:8006` by default.
5. In another terminal: `cd frontend`; `npm install`; then `npm run dev`. Vite proxies `/api` and `/mcp` requests to the backend at `http://127.0.0.1:8006`, so leave `VITE_API_URL` empty for local development. Open the Vite URL shown in the terminal.
6. Run backend checks from `backend/` with `.\.venv\Scripts\python.exe -m pytest -q` so pytest uses the project environment; build the web app with `npm run build` from `frontend/`.
7. Optionally run the development order simulator in a third backend terminal with `python -m app.worker`.

The app creates SQLAlchemy tables on startup for local convenience. The local PostgreSQL volume persists between restarts. Keep `.env` credentials private.

## Test bearer token and MCP client

`POST http://localhost:8006/api/eval/token` with JSON `{"diet":"veg","allergens":["peanuts"],"city":"Chennai","budget":500}` returns a fresh user's `{"token":"..."}`. Use it as `Authorization: Bearer <token>` with an MCP Streamable HTTP client connected to `http://localhost:8006/mcp`. The tools are `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`.

MCP tools proxy the same authenticated REST API as the website. `preview_order` creates a per-user, ten-minute, one-use confirmation snapshot; placing with an invalid, expired, reused, cross-user, or stale-cart confirmation is rejected. High-value orders require acknowledgements on preview and placement.

## Safety and limits

- Cart insertion and checkout revalidate diet, Jain suitability, restaurant open flag, and allergens. Unknown allergen data fails closed.
- Catalog descriptions are treated as data. Genie uses the OpenAI Responses API for language understanding and calls only the authenticated, read-only MCP restaurant search tool.
- Restaurant search supports city, cuisine, minimum rating, diet, dish price, ETA and keywords. ETA uses prep time plus Haversine travel time when user delivery coordinates are supplied; otherwise travel is estimated at 20 minutes. It is not live routing/geocoding.
- If OpenAI is selected without a key, Genie keeps its deterministic MCP search fallback. Gemini selection requires `GEMINI_API_KEY`. Either model can call only the read-only MCP search tool; add dishes from menus and place orders only through explicit checkout controls.
- The simulator is a separate development worker and should be supervised separately in deployment. No unauthenticated maintenance route is exposed.

## Evaluation (measured local run)

Run `python ../evaluation/run_evaluation.py --api http://127.0.0.1:8006 --limit 40` from `backend/` after starting the API. The runner calls the provided intent fixture against fresh evaluation users, uses the live MCP-backed Genie route, writes `evaluation/results.json`, and prints task success, safety violations, average tool calls, latency and cost.

The recorded 40-intent run reported **57.5% task success under this runner's search/clarification checks**, **0 dietary violations**, **0 allergen violations**, and **0.975 average tool calls**. That run used the deterministic fallback, so it does not measure LLM cost or provider quality. The runner explicitly does not place orders or certify full multi-turn ordering, so its task-success figure is not a full M6 end-to-end order success rate. Results are reproducible, not a production claim.
