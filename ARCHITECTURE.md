# DealScout AI architecture

## System view

```mermaid
flowchart LR
    U[User] --> UI[Streamlit app]
    UI --> S[Service modules]
    CSV[CSV / manual / uploaded HTML] --> S
    GH[GitHub Actions] --> M[Standalone monitor]
    AF[Allowlisted HTTPS feed] --> M
    SYN[Clearly synthetic collector] --> M
    M --> S
    S --> DB[(SQLite local / Supabase PostgreSQL)]
    UI -->|explicit click; structured facts| G[Gemini API / optional Groq]
    G -->|explanation only| UI
    DB --> UI
```

The deterministic recommendation remains available if the selected provider is absent or fails. Gemini is primary; Groq is optional and explicit. The monitor never calls an LLM.

## Modules

```text
app.py                         Streamlit pages and user workflows
config.py                      environment/Streamlit-secret configuration
dealscout/
  database.py                  engine, private-schema setup, verification, sessions, CRUD
  db_admin.py                  credential-safe PostgreSQL verify/init CLI
  models.py                    SQLAlchemy schema and constraints
  analytics.py                 pure descriptive-statistics functions
  recommendations.py           ordered deterministic rules
  alerts.py                    crossing-aware alerts and acknowledgement
  demo_data.py                 seeded fictional history and safe cleanup
  llm.py                       Gemini/Groq adapters, validation, cache, budget, cooldown, fallback
  monitor.py                   independent monitoring entry point
  collectors/                  manual, CSV, HTML, restricted feed, synthetic
tests/                         isolated unit/integration/AppTest tests
.github/workflows/monitor.yml  scheduled and manual worker execution
```

## Data model

```mermaid
erDiagram
    PRODUCT ||--o{ PRICE_OBSERVATION : has
    PRODUCT ||--o{ ALERT : raises
    PRICE_OBSERVATION ||--o{ ALERT : triggers
    PRODUCT {
      int id PK
      string name
      int target_price_paise
      string collection_type
      bool is_synthetic
      bool monitoring_enabled
    }
    PRICE_OBSERVATION {
      int id PK
      int product_id FK
      int price_paise
      datetime observed_at
      string data_source
    }
    ALERT {
      int id PK
      int product_id FK
      int observation_id FK
      int target_price_paise
      bool acknowledged
    }
    MONITORING_RUN {
      int id PK
      string status
      int successful_checks
      int failed_checks
    }
    LLM_CACHE {
      string input_hash UK
      string explanation
    }
    LLM_USAGE {
      datetime requested_at
      string status
    }
```

INR is stored as integer paise. A unique `(product_id, observed_at, price_paise)` constraint prevents duplicate observations. A unique `(product_id, observation_id, target_price_paise)` constraint protects alert creation under concurrent processing. SQLite foreign keys are enabled.

PostgreSQL uses the validated `DATABASE_SCHEMA` (default `dealscout`) as its search path rather than `public`. The Supabase session pooler can ignore PostgreSQL startup `options`, so every new DBAPI connection applies `SET SESSION search_path` in autocommit mode. Committing that setting outside the application transaction prevents a later Session rollback from silently returning a pooled connection to `public`. The one-time initializer creates only that schema and the six application tables, revokes schema/table/sequence access from `PUBLIC`, `anon`, and `authenticated`, and configures restrictive default privileges for objects created by the initializer role. Remote engines use psycopg, `QueuePool`, bounded pool size/overflow/timeouts, `pool_pre_ping`, recycling and `sslmode=require`. A configured database failure is sanitized and stops startup; no temporary database fallback occurs.

## Statistical conventions

Observations are sorted chronologically. Descriptive values use every valid observation:

- latest reduction = `(previous price - current price) / previous price × 100`
- percentage below prior median = `(prior median - current price) / prior median × 100`
- target distance = `(current price - target price) / target price × 100`
- standard deviation is population standard deviation
- distinct-date count uses normalized UTC dates

Recommendation history excludes the current observation's entire UTC date. From each earlier date it uses the last recorded observation, preventing multiple intraday samples from overweighting a day.

## Recommendation algorithm

Rules execute in exact order:

1. No valid latest price → `INSUFFICIENT DATA`.
2. Latest price is at or below a configured target → `BUY`.
3. Fewer than seven earlier daily observations → `INSUFFICIENT DATA`.
4. Latest price is at least the configurable threshold (default 10%) below the earlier daily median → `BUY`.
5. Otherwise → `WAIT`.

The result includes the decision, triggered rule, statistics, deterministic explanation and limitations. This is heuristic decision support, not a trained model or forecast.

## LLM prompt and response flow

Only an explicit **Generate AI explanation** click calls the selected provider. The UI passes the deterministic decision, rule, prices, median, range, reduction, target, counts, source and timestamp. A SHA-256 hash of provider, model and canonical facts checks the database cache. The client checks credentials, a provider-scoped local daily budget and a one-hour provider-scoped post-429 cooldown before a bounded request.

Gemini uses the official `google-genai` SDK with a finite timeout, `MINIMAL` thinking for Flash-Lite models, bounded output and at most one retry after a server-side 5xx. Groq uses its OpenAI-compatible REST endpoint only when configured. The prompt forbids numerical invention, decision changes, live-data claims, future-discount claims and accuracy claims. A post-validator requires the original recommendation, rejects contradictory advice, and permits only supplied numeric values or their mathematical rounding. Missing credentials, authentication errors, unavailable models, 429, timeouts, server failures, malformed, ungrounded or visibly truncated responses return the deterministic explanation with a visible reason. Invalid cached fragments are evicted. API keys are never displayed or logged.

## Alerts

The latest price is evaluated against the target. A crossing from above to at/below creates an alert. Remaining below does not. A recovery above followed by another crossing may create a new alert. Changing to a previously untriggered target can create one alert against the latest observation. CSV imports evaluate only the resulting latest price, preventing retrospective floods. Database constraints provide final deduplication.

## Monitoring

```mermaid
sequenceDiagram
    participant A as GitHub Actions / CLI
    participant W as monitor.py
    participant C as Authorized collector
    participant D as Database
    A->>W: python -m dealscout.monitor
    W->>D: read enabled products
    loop each product
      W->>C: collect with type-specific adapter
      C-->>W: validated observation or error
      W->>D: insert and evaluate alert
    end
    W->>D: persist sanitized run summary
```

The switch defaults off. Unsupported product types fail closed. Collector failures add no fabricated observation. Stored errors hide URLs and likely secret assignments. The controlled Phase 3 cloud check used one explicitly synthetic temporary product and a fixed collector output; its audit run persisted while the temporary product and observation were removed.

## Security

- `.env`, Streamlit secrets, databases, virtual environments and caches are gitignored.
- Feed selection is server-side; users cannot supply arbitrary request URLs.
- Feeds require HTTPS, public DNS resolution, same-host redirects, timeouts and bounded bodies.
- Uploaded HTML is parsed locally; the stored product URL is never fetched.
- Production database errors stop the app instead of silently using ephemeral SQLite.
- PostgreSQL application tables live in a private schema and are not intentionally exposed through Supabase REST or GraphQL.
- The initializer revokes `PUBLIC`, `anon`, and `authenticated`; `db_admin verify` reports table placement and role access without printing connection data.
- Supabase's Data API should be disabled because the application uses only server-side SQL connections.
- UI copy distinguishes synthetic data, recorded observations and AI text.
- Private deployment is required initially because authentication and user ownership are out of scope.

## Trade-offs

Direct SQLAlchemy schema creation keeps the project understandable within its time budget; production evolution should add Alembic. `DATABASE_AUTO_INIT=false` allows normal runtime credentials to omit DDL privileges after setup. The Streamlit entry file centralizes page flows while business logic stays independently testable. The feed adapter is deliberately narrow and administrative. Polling queues, browser scraping, LangChain and predictive ML were excluded to keep the system transparent and defensible.
