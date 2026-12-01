# Deployment guide

The existing Supabase database and Gemini integration were verified from local development, but the Streamlit application and GitHub workflow have not been deployed. Complete the remaining steps manually and keep free-tier limits visible.

## 1. Google Gemini (primary)

1. Sign in to Google AI Studio and create a Gemini Developer API key under the current free-tier terms.
2. Do not enable paid billing or a paid fallback.
3. Keep `GEMINI_MODEL` configurable. As verified on 1 December 2026, Google's official API metadata lists `gemini-3.1-flash-lite` with `generateContent`, and the official pricing page lists standard text input/output as free of charge on the free tier. Free-tier prompts and responses may be used to improve Google's products; review current terms before using sensitive data.
4. Add the key only to local `.env` and hosted secrets, never Git.
5. Flash-Lite requests use compatible `MINIMAL` thinking. After deployment, request one explanation and verify the UI reports **AI-generated** with provider `gemini`. A model lookup alone does not verify generation, and transient provider errors should visibly fall back.

Official references: [Gemini models](https://ai.google.dev/gemini-api/docs/models), [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing/), and [Google Gen AI Python SDK](https://googleapis.github.io/python-genai/).

Groq remains optional. To use it explicitly, set `LLM_PROVIDER=groq`, `GROQ_API_KEY`, and `GROQ_MODEL`; it is not an automatic fallback and no paid fallback is enabled.

## 2. Supabase PostgreSQL

1. Create a free Supabase project in a suitable region and store its password securely.
2. Open **Connect** and choose the **session pooler** connection string shown by Supabase.
3. The URI may begin `postgresql://` or `postgresql+psycopg://`; the app normalizes the former.
4. Replace `[YOUR-DATABASE-PASSWORD]`; do not leave the bracketed placeholder in `.env`. Percent-encode reserved characters such as `&`, `#`, `?`, `@` or spaces.
5. Configure the private schema and bounded pool:

```dotenv
DATABASE_URL=postgresql://postgres.PROJECT_REF:ENCODED_PASSWORD@POOLER_HOST:5432/postgres
DATABASE_SCHEMA=dealscout
DB_CONNECT_TIMEOUT_SECONDS=10
DB_POOL_SIZE=5
DB_MAX_OVERFLOW=2
DB_POOL_RECYCLE_SECONDS=300
DATABASE_AUTO_INIT=true
```

The application also passes `sslmode=require`; the client refuses a plaintext connection. In **Database Settings → SSL Configuration**, enable server-side SSL enforcement so the pooler-to-Postgres leg is encrypted too. For certificate and hostname verification, follow Supabase's current `verify-full`/CA instructions before changing the application configuration.

6. Verify connectivity without printing credentials, then initialize only the private application schema:

```powershell
.\.venv\Scripts\python.exe -m dealscout.db_admin verify
.\.venv\Scripts\python.exe -m dealscout.db_admin init
```

Expected initialization creates `products`, `price_history`, `alerts`, `monitoring_runs`, `llm_cache`, and `llm_usage` in `dealscout`, not `public`. Re-run `verify`; it reports table counts, public-schema collisions, and unauthorized SQL-role schema access.

Phase 3 actual result on 1 December 2026: authentication, `SELECT 1`, QueuePool health and TLS succeeded; all six tables were initialized in `dealscout`; zero application tables existed in `public`; and no unauthorized schema/table/sequence grants were found. The session pooler ignored startup search-path options, so the application now sets the private search path on every physical connection outside transactions.

7. This app never uses Supabase client libraries, REST, or GraphQL. Open the Dashboard's **Data API integration overview** and turn **Enable Data API** off. Also leave `dealscout` out of **Exposed schemas** and disable **Automatically expose new tables**. The initializer independently revokes `PUBLIC`, `anon`, and `authenticated` access, providing defense in depth.

8. Load demo data once from **Data collection → Demo data**, then run it again to confirm all created counts are zero. The verified cloud totals are six synthetic products, 365 observations and two alerts; two subsequent loader passes each created zero rows.

9. Optional least-privilege runtime role: create it manually in the Supabase SQL editor after schema initialization. Use a new strong password stored only in secret managers:

```sql
create role dealscout_runtime login password 'GENERATE_A_STRONG_UNIQUE_PASSWORD';
grant connect on database postgres to dealscout_runtime;
grant usage on schema dealscout to dealscout_runtime;
grant select, insert, update, delete on all tables in schema dealscout to dealscout_runtime;
grant usage, select on all sequences in schema dealscout to dealscout_runtime;
alter default privileges for role postgres in schema dealscout
  grant select, insert, update, delete on tables to dealscout_runtime;
alter default privileges for role postgres in schema dealscout
  grant usage, select on sequences to dealscout_runtime;
```

Use `[ROLE].[PROJECT_REF]` as the session-pooler username, set `DATABASE_AUTO_INIT=false`, and verify the app can read/write. Do not grant this role `CREATE` on the database or schema. Keep the administrator URL offline for future migrations.

Do not use SQLite for cloud persistence: Streamlit containers can restart or be replaced. Supabase free projects may pause after inactivity and have connection limits. A paused or misconfigured database produces a visible failure; the app will not substitute temporary storage.

Official references: [Supabase database connections](https://supabase.com/docs/guides/database/connecting-to-postgres), [securing the Data API](https://supabase.com/docs/guides/api/securing-your-api), and [SSL enforcement](https://supabase.com/docs/guides/platform/ssl-enforcement).

## 3. Private GitHub repository

Phase 4 publication target:

- Repository: `VishvatejR/DealScout-AI`
- URL: `https://github.com/VishvatejR/DealScout-AI`
- Default branch: `main`
- Visibility: private

Before publication, the GitHub API confirmed the repository was private and empty and that the connected account had administrator/push permission. The publication scan covered every intended file plus all existing local history and found zero configured credential values. The local repository had no earlier commits.

The publication sequence uses a normal upstream push, never a force-push:

```powershell
git add .
git commit -m "Publish DealScout AI"
git remote add origin https://github.com/VishvatejR/DealScout-AI.git
git push -u origin main
```

Phase 4 result: the reviewed 41-file source tree was published successfully to private `main`; the initial publication commit was `b5241fa`. No force-push or visibility change was used.

`.env`, `.streamlit/secrets.toml`, `.venv`, database files and caches must remain absent from the commit. If Git authentication is requested, use Git Credential Manager's official browser sign-in; never place a token in the remote URL.

## 4. Streamlit Community Cloud

1. Sign in at `https://share.streamlit.io`, switch to the `VishvatejR` workspace, and select **Create app**.
2. Enter repository `VishvatejR/DealScout-AI`, branch `main`, and main file `app.py`.
3. Request custom subdomain `dealscout-ai`. If it is already taken, choose a close private alternative; availability is assigned by Streamlit.
4. Open **Advanced settings**, choose Python `3.13`, and paste the contents of the ignored local `.streamlit/secrets.toml` into the Secrets field. Do not upload or commit that file.
5. The prepared file contains the equivalent of the following redacted configuration:

```toml
APP_ENV = "production"
DATABASE_URL = "postgresql+psycopg://...session-pooler..."
DATABASE_SCHEMA = "dealscout"
DATABASE_AUTO_INIT = "false"
LLM_PROVIDER = "gemini"
GEMINI_API_KEY = "..."
GEMINI_MODEL = "gemini-3.1-flash-lite"
LLM_TIMEOUT_SECONDS = "20"
LLM_MAX_REQUESTS_PER_DAY = "100"
MONITORING_ENABLED = "false"
```

6. Deploy from the private repository. Private repositories produce private apps by default, but immediately open **Settings → Sharing** and confirm **Only specific people can view this app**. Never select the public/searchable option. Community Cloud currently permits one private app per account.
7. Invite only the interview reviewer addresses that require access. This project has no built-in authentication or multi-tenant isolation.
8. Add a uniquely labelled temporary product, reboot the app, confirm persistence, and then remove only that temporary product.
9. Request one explanation and confirm the visible AI-generated provider/model label and unchanged deterministic recommendation.

The application rejects SQLite whenever `APP_ENV` is `production` or `cloud`, so a missing or malformed PostgreSQL cloud configuration fails closed instead of starting with ephemeral storage. Linux CPython 3.13 wheel resolution succeeded for the complete dependency set during Phase 4.

Free Streamlit apps can hibernate and do not guarantee continuous uptime. Hibernation does not stop the separate GitHub monitor.

## 5. GitHub Actions monitoring

The workflow runs at `17 0,12 * * *` (00:17 and 12:17 UTC; approximately 05:47 and 17:47 IST) and supports manual dispatch.

Configure these repository settings before the first manual run:

- Required Actions secret: `DATABASE_URL` — Supabase session-pooler URI.
- Required Actions variables: `DATABASE_SCHEMA=dealscout`, `DATABASE_AUTO_INIT=false`, and `MONITORING_ENABLED=false`.
- Optional authorized-feed secret: `AUTHORIZED_FEEDS_JSON`.
- Optional authorized-feed variable: `AUTHORIZED_FEED_NAMES`.

No Gemini key is required or supplied to this workflow; monitoring never calls an LLM.

If using an authorized feed, set `AUTHORIZED_FEEDS_JSON`, for example:

```json
[{"name":"vendor-demo","url":"https://trusted.example/feed.json","format":"json","product_key":"sku-123"}]
```

Then set `AUTHORIZED_FEED_NAMES=vendor-demo`. Provision feed products administratively with `collection_type=authorized_feed`, a stored URL value matching the feed name and monitoring enabled. Synthetic products must be explicitly synthetic.

Keep `MONITORING_ENABLED=false` until the deployed app and database settings have been checked. When explicitly ready, change it to `true`, manually run **DealScout price monitor**, and inspect both the workflow log and database run record before relying on the schedule.

The workflow supports manual dispatch and runs at `17 0,12 * * *` (00:17 and 12:17 UTC; approximately 05:47 and 17:47 IST) on `ubuntu-latest` with Python 3.13. It has read-only repository permissions, disabled checkout credential persistence, a ten-minute timeout and non-cancelling concurrency protection. Scheduled workflows may start late, can be disabled after repository inactivity and consume Actions quota.

## Verification checklist

- App loads without database error.
- A product remains after a cloud restart.
- Manual and CSV observations persist and display in IST.
- A target crossing creates one alert; recovery and another crossing creates a second.
- Demo labels remain visible on list, detail and alert screens.
- Gemini output is labelled AI-generated; failures show deterministic fallback without changing the rule-based decision.
- A manual Action writes a monitoring-run record.
- No secret value appears in browser output or logs.
- Supabase Data API is disabled; `dealscout` is absent from exposed schemas; `db_admin verify` reports zero application tables in `public` and zero unauthorized schema roles.

Do not claim deployment success until the hosted URL and manual GitHub workflow are tested. Local Streamlit-to-Supabase rendering, reconnect persistence, a controlled monitoring run, and genuine Gemini generation/cache behavior have already been verified.

## Troubleshooting

- **PostgreSQL authentication failure:** replace the password placeholder, verify the session-pooler username has the `.PROJECT_REF` suffix, percent-encode the real password, and reset it in Supabase if necessary.
- **PostgreSQL network failure:** verify the session pooler host/port copied from **Connect**, project state and TLS; do not use cloud SQLite.
- **Too many connections:** confirm the pooler address and wait for stale free-tier connections to clear.
- **Gemini 400:** verify the model's supported generation configuration. The current `gemini-3.1-flash-lite` path uses `MINIMAL` thinking.
- **Gemini 401/403:** rotate the hosted key and ensure no whitespace was copied.
- **Gemini 404:** choose a model currently listed by Google; availability is checked on an explicit request.
- **Gemini 429:** fallback activates with a one-hour provider-scoped cooldown; review the current free-tier limit.
- **Gemini 503:** high demand is usually transient; DealScout returns deterministic fallback and a later explicit click may retry.
- **Action says disabled:** set the GitHub repository variable, not only Streamlit secrets.
- **Feed rejected:** verify allowlist name, public HTTPS and same-host redirects.
- **Streamlit sleeps:** expected on free tier; open the URL to wake it.
