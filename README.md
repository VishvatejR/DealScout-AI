# DealScout AI

DealScout AI is a cloud-ready Streamlit application for maintaining a product watchlist, recording historical INR prices, visualizing trends, producing transparent **BUY / WAIT / INSUFFICIENT DATA** recommendations, and generating optional AI explanations. Recorded observations are never represented as live quotes.

The project is designed as an interview-demonstrable engineering system: its recommendation is deterministic and independently testable, the LLM may explain but cannot change the decision, and every automated data source is explicitly authorized or visibly synthetic.

## Implemented features

- Persistent SQLAlchemy models for products, price history, alerts, monitoring runs, LLM cache and usage
- SQLite locally and PostgreSQL/Supabase through `DATABASE_URL`; remote connections require TLS and use a private `dealscout` schema
- Integer-paise money storage, UTC timestamps, foreign keys and database uniqueness constraints
- Add, edit, search, filter and confirmation-protected deletion of watchlist products
- Validated manual observations, CSV history imports and authorized uploaded-HTML parsing
- Restricted, server-allowlisted HTTPS CSV/JSON feed collector with SSRF controls, response-size bound and timeouts
- Six fictional demo products with 365 reproducible observations across varied price scenarios
- Descriptive statistics, Plotly history chart, target line and source/freshness display
- Ordered rule-based recommendation engine with the current date excluded from its historical baseline
- Crossing-aware persistent alerts, acknowledgement and safe handling of target changes/imports
- On-demand Gemini explanation with optional Groq provider, deterministic fallback, grounded-response validation, provider-aware cache, daily budget, quota cooldown and safe error handling
- Independent `python -m dealscout.monitor` worker and twice-daily GitHub Actions workflow
- Credential-safe `python -m dealscout.db_admin` PostgreSQL verification/initialization command
- 40 passing isolated pytest tests plus one explicitly opt-in PostgreSQL integration test

## Technology

Python 3.13, Streamlit, SQLAlchemy, SQLite/PostgreSQL (psycopg), Pandas, NumPy, Plotly, BeautifulSoup, Requests, python-dotenv, the official `google-genai` SDK, pytest, GitHub Actions and Streamlit Community Cloud. Groq's OpenAI-compatible API remains an optional provider.

## Architecture summary

`app.py` is a thin UI over reusable modules in `dealscout/`. Both the UI and scheduled monitor use the same transactional database, collector, alert and recommendation logic. The LLM receives structured, already-calculated facts only after a user clicks the explanation button. See [ARCHITECTURE.md](ARCHITECTURE.md) for data flow and trade-offs.

## Windows setup

```powershell
cd C:\Users\vishv\DealScout-AI
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
Copy-Item .env.example .env
streamlit run app.py
```

If PowerShell blocks activation, run `.\.venv\Scripts\python.exe -m streamlit run app.py` directly. The default local database is created at `data/dealscout.db` and persists across restarts.

## Demo walkthrough

1. Open **Data collection → Demo data** and select **Load demo data**.
2. Inspect summaries on **Overview** and filter fictional products on **Watchlist**.
3. Open **Product details** to compare price-drop, rising-price and insufficient-history scenarios.
4. Add a real watchlist product, enter a manual recorded price, then set a target.
5. Download the sample CSV or upload `data/sample_product.html` to exercise genuine parsing.
6. Generate an explanation. Without the selected provider's key—or on any provider failure—the app visibly returns the deterministic fallback.
7. Remove demo data; user-entered products and observations remain intact.

## Configuration

Copy `.env.example` to `.env`. Never commit `.env` or `.streamlit/secrets.toml`.

- `DATABASE_URL`: SQLite locally; use a Supabase **session pooler** PostgreSQL URI in deployment.
- `DATABASE_SCHEMA`: PostgreSQL application schema, default `dealscout`. Do not add it to Supabase Data API exposed schemas.
- `DATABASE_AUTO_INIT`: keep `true` only for local development or one-time setup; use `false` with a least-privilege runtime role.
- `DB_CONNECT_TIMEOUT_SECONDS`, `DB_POOL_SIZE`, `DB_MAX_OVERFLOW`, `DB_POOL_RECYCLE_SECONDS`: bounded SQLAlchemy pool settings.
- `LLM_PROVIDER`: `gemini` by default; set `groq` only to explicitly use the optional provider.
- `GEMINI_API_KEY`: Gemini Developer API key, read from `.env` or hosted secrets and never displayed.
- `GEMINI_MODEL`: defaults to `gemini-3.1-flash-lite`; model availability and free-tier terms can change.
- `GROQ_API_KEY` / `GROQ_MODEL`: optional alternative-provider settings.
- `LLM_MAX_REQUESTS_PER_DAY`: application-side request ceiling, not a provider quota claim.
- `MONITORING_ENABLED`: defaults to `false`; enable only with durable cloud storage configured.
- `AUTHORIZED_FEED_NAMES`: comma-separated server-side feed identifiers.
- `AUTHORIZED_FEEDS_JSON`: secret JSON array of `{name,url,format,product_key}` definitions for the monitor.

An Amazon URL is stored as metadata only. It never enables scraping.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

Latest Phase 4 result: **40 passed, 1 skipped in 4.96 seconds**. The skipped test requires both `DEALSCOUT_ALLOW_POSTGRES_TESTS=true` and a separately enabled `DEALSCOUT_TEST_POSTGRES_URL`; ordinary `pytest` never reads the configured cloud `DATABASE_URL`. The opt-in test was previously run against the authorized Supabase PostgreSQL connection and passed independently (**1 passed in 3.50 seconds**). Provider-failure, retry, cache and quota paths remain mocked, while a genuine Gemini generation and UI cache hit were verified earlier without spending additional quota during deployment preparation.

For a configured PostgreSQL database:

```powershell
.\.venv\Scripts\python.exe -m dealscout.db_admin verify
.\.venv\Scripts\python.exe -m dealscout.db_admin init   # one-time DDL/security setup
```

These commands never print connection details. `init` creates only the private application schema and six application tables, and revokes `PUBLIC`, `anon`, and `authenticated` access where those roles exist.

## Scheduled monitor

```powershell
.\.venv\Scripts\python.exe -m dealscout.monitor
```

It safely reports that monitoring is disabled until `MONITORING_ENABLED=true`. It never calls the LLM. Supported automated types are visibly synthetic demo products and administrator-configured authorized feeds.

## Known limitations

- No built-in authentication or per-user tenancy; deploy privately at first.
- No live marketplace API is bundled and no Amazon scraping is performed.
- Telegram notification delivery is not implemented; alerts are persistent in-app records.
- Feed definitions use the stored product URL field as an administrator-configured feed identifier for monitored feed products.
- SQLite is for local development only; Streamlit's container filesystem is not durable storage.
- The genuine Phase 3 Gemini request succeeded, but provider capacity and quotas can still change; every failure remains deterministic.
- Supabase PostgreSQL is verified through its session pooler: authentication, `SELECT 1`, TLS, pool reuse, the private six-table schema, permissions, demo counts and reconnect persistence all passed on 1 December 2026.
- The controlled cloud run left one successful `monitoring_runs` audit record. Its uniquely labelled temporary product and observation were removed; the six-product demo dataset was unchanged.
- The Data API-disabled state is developer-confirmed in the Supabase Dashboard. SQL checks independently confirmed zero application tables in `public` and no access for `PUBLIC`, `anon`, or `authenticated`, but PostgreSQL does not expose the Dashboard toggle as a reliable database setting.
- `sslmode=require` encrypts the client-to-pooler connection but does not verify the server certificate; production can be strengthened with Supabase's CA and `verify-full` in a future migration.
- A dedicated least-privilege runtime database role has not yet been created; the setup credential should not be used as the long-lived hosted runtime credential.
- GitHub scheduled execution and hosted deployment remain unverified and disabled.

Deployment steps and free-tier caveats are in [DEPLOYMENT.md](DEPLOYMENT.md). Verified and unverified scope is tracked in [IMPLEMENTATION_STATUS.md](IMPLEMENTATION_STATUS.md).

## Future improvements

Add authenticated multi-user ownership, a first-party marketplace API adapter, Alembic migrations, optional Telegram delivery, a dedicated least-privilege runtime role, richer health charts and hosted end-to-end tests.
