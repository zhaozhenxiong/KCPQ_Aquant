# QuantDinger — Development Guide

## Prerequisites

| Tool | Version | Notes |
|------|---------|-------|
| Docker & Docker Compose | 20+ | required for the default setup |
| Python | 3.10+ | only if running backend outside Docker |
| Node.js | 22 LTS | desktop and mobile source tests/builds |

## Quick Start (Docker)

```bash
# 1. Clone
git clone https://github.com/<your-org>/quantdinger.git
cd quantdinger

# 2. Configure and generate local credentials
python scripts/bootstrap_env.py
# Edit .env to set administrator credentials and optional integrations.
# The same project-root `.env` also contains image and port settings.

# 3. Launch
docker compose up -d --build

# 4. Open http://localhost:8888
```

The stack includes:

| Service | Port | Description |
|---------|------|-------------|
| `frontend` | 8888 | Nginx serving Vue SPA |
| `backend` | 5000 | Flask API (gunicorn) |
| `postgres` | 5432 | PostgreSQL 18 |
| `redis` | 6379 | Cache layer (LRU, 128 MB) |

## Project Structure

```
quantdinger/
├── backend_api_python/          # Flask API
│   ├── app/
│   │   ├── config/              # Settings, API keys, DB config
│   │   ├── data_providers/      # Market data fetchers (crypto, forex, …)
│   │   ├── data_sources/        # Native exchange and broker adapters
│   │   ├── routes/              # Flask Blueprints (REST endpoints)
│   │   ├── services/            # Business logic (strategy, trading, AI, …)
│   │   └── utils/               # DB helpers, auth, caching, logger
│   ├── migrations/              # SQL schema + seed data
│   ├── gunicorn_config.py       # Production WSGI config
│   ├── run.py                   # App entrypoint
│   ├── Dockerfile
│   └── requirements.txt
├── docs/                        # Changelog, architecture notes
├── docker-compose.yml           # frontend service pulls ghcr.io/.../kcpq-frontend
├── docker-compose.ghcr.yml      # backend, frontend, and mobile pulled from GHCR (zero-clone deploy)
└── README.md
```

## Running Backend Locally (without Docker)

```bash
python scripts/bootstrap_env.py
cd backend_api_python
python -m venv .venv && source .venv/bin/activate  # or .venv\Scripts\activate on Windows
pip install -r requirements.txt
# Edit ../.env and set DATABASE_URL for the host PostgreSQL endpoint.
python run.py
```

The dev server starts on `http://localhost:5000` with auto-reload.

## Frontend and mobile source

The repository contains the desktop source in `QuantDinger-Vue/` and the mobile source in `QuantDinger-Mobile/`. A root version tag runs three independent release workflows:

- `docker-publish.yml` publishes `ghcr.io/zhaozhenxiong/kcpq-backend`.
- `frontend-publish.yml` publishes `ghcr.io/zhaozhenxiong/kcpq-frontend`.
- `mobile-publish.yml` publishes `ghcr.io/zhaozhenxiong/kcpq-mobile`.

Each workflow builds `linux/amd64 + linux/arm64` images with Buildx, pushes semantic-version aliases and `latest`, and signs the image digest with Cosign keyless signing. Frontend and mobile static bundles use distinct `kcpq-frontend-dist.tar.gz` and `kcpq-mobile-dist.tar.gz` Release asset names, with adjacent SHA-256 files.

Both Compose files reference these images by default. To pin a version while testing:

```bash
# Project-root .env (sibling of docker-compose.yml)
# Common: bump all three sides together
echo "IMAGE_TAG=5.0.1" >> .env

# Or pin only frontend (testing a UI hotfix against stable backend)
# echo "FRONTEND_TAG=5.0.1" >> .env

docker compose pull frontend
docker compose up -d frontend
```

Resolution order: `FRONTEND_TAG` (or `BACKEND_TAG` / `MOBILE_TAG`) → `IMAGE_TAG` → `latest`.

The containers read `BACKEND_URL` at start time and substitute it into the nginx config via the official `nginx:alpine` envsubst hook, so the same images work for Compose and direct `docker run`.

### Building frontend from local source

Layer the `docker-compose.build.yml` override on top to build the tracked `./QuantDinger-Vue/` source. The main `docker-compose.yml` only declares `image:` for frontend; the override adds the `build:` block:

```bash
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build

# Rebuild after editing Vue source:
docker compose -f docker-compose.yml -f docker-compose.build.yml build frontend

# Apply runtime config changes only:
docker compose restart frontend
```

Tip: drop `COMPOSE_FILE=docker-compose.yml:docker-compose.build.yml` into your root `.env` and plain `docker compose up --build` will pick up both files.

Key behaviour:

- **Without the override**: Compose pulls `ghcr.io/zhaozhenxiong/kcpq-frontend:<tag>` as usual; the local source directory is not used for the image build.
- **With the override**: Compose builds from `./QuantDinger-Vue/` (or `FRONTEND_SRC_PATH` if set) and tags the result with whatever `FRONTEND_TAG` / `IMAGE_TAG` resolves to. The locally built image then satisfies plain `docker compose up` for subsequent runs until you `docker compose pull frontend` to overwrite it.

Source path override:

```bash
FRONTEND_SRC_PATH=/abs/path/to/QuantDinger-Vue \
  docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

Default backend behaviour is unaffected — it still builds from this repo's `backend_api_python/`. Only the frontend service uses the image/override-build split.

## Adding a New Data Source

1. Create `backend_api_python/app/data_sources/<name>.py` implementing a class
   with `get_ticker(symbol)` and `get_kline(symbol, timeframe, limit)`.
2. Register it in `data_sources/factory.py`.
3. If it serves the global market dashboard, add a fetcher in
   `data_providers/` and wire it into the fallback chain.

## Adding a New Exchange (Live Trading)

1. Create `backend_api_python/app/services/live_trading/<exchange>.py`
   inheriting from `BaseLiveTrading`.
2. Implement `place_order`, `cancel_order`, `get_balance`, etc.
3. Register in `live_trading/factory.py`.

## Environment Variables

See `backend_api_python/env.example` for the full list.  Key variables:

| Variable | Required | Description |
|----------|----------|-------------|
| `SECRET_KEY` | **yes** | JWT signing key — must be changed from default |
| `ADMIN_USER` / `ADMIN_PASSWORD` | yes | Initial admin credentials |
| `TWELVE_DATA_API_KEY` | no | Twelve Data for forex/commodities |
| `ADANOS_API_KEY` | no | Optional Adanos Market Sentiment for US stock tickers |
| `OPENAI_API_KEY` or `OPENROUTER_API_KEY` | no | AI analysis features |
| `CACHE_ENABLED` | no | Set `true` to use Redis (auto-set in Docker) |

## Testing

```bash
cd backend_api_python
pip install pytest
pytest tests/ -v
```

## Troubleshooting

- **First-time Docker install or pull failures** - see the bilingual [Installation Troubleshooting](docs/deployment/INSTALL_TROUBLESHOOTING.md) guide for Docker Desktop proxy setup, Docker Hub pull errors, and Postgres data-version issues.

- **"apikey parameter is incorrect"** from Twelve Data — verify `TWELVE_DATA_API_KEY` in `.env`; Chinese stock data requires a paid plan.
- **Heatmap "暂无数据"** — usually caused by NaN in yfinance data; the global JSON encoder now sanitises all NaN/Inf to `null`.
- **Redis connection refused** — ensure `redis` service is running (`docker compose up -d redis`); set `CACHE_ENABLED=false` to fall back to in-memory cache.
