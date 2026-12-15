# Campus Watch: Drone Security Analyst

Campus Watch is a local-first prototype for reviewing simulated campus drone patrols. It joins time-stamped text descriptions of video frames with telemetry and operational context, raises rule-based incidents, and makes the resulting evidence searchable in a Streamlit dashboard.

> **Prototype boundary:** the supplied “video” is a text frame log, not pixels or a live camera stream. Object/event extraction operates on those descriptions. The prototype does not connect to a drone, dock, camera, or flight-control system.

## What it does

- Loads `frames.txt`, `telemetry.csv`, `drones.csv`, and supporting context logs from `data/input/`.
- Normalizes timestamps and joins telemetry to frames by frame identifier during import. Unmatched records are retained and reported; timestamp/drone fallback matching is not implemented.
- Extracts object/event facts from frame descriptions and indexes observations in SQLite by time, date, zone, drone, and object.
- Groups consecutive observations into incidents and applies rules for smoke/fire, fence crossing, restricted entry, nighttime loitering, unknown vehicles, gate-open events, drone faults, low battery, and missed patrols.
- Shows daily metrics, an object chart, searchable frame records, alerts, drone telemetry health, and ingestion warnings in Streamlit.
- Provides evidence-grounded summaries and question answering. Groq is optional; without a working model endpoint the application uses deterministic/offline responses.
- Supports maintenance email over SMTP and optional SNS alert delivery. Notifications default to dry-run mode.

## Run locally (uv + Git Bash)

From the repository root:

```bash
uv sync
cp .env.example .env
```

Edit `.env` and set at minimum `GROQ_API_KEY` if you want model-generated answers. The API key is optional; leave it blank to use deterministic fallbacks. For the installed Groq SDK, use the API origin as the base URL; the SDK adds `/openai/v1/...` itself:

```dotenv
GROQ_API_KEY=your_groq_api_key
GROQ_BASE_URL=https://api.groq.com
GROQ_MODEL=openai/gpt-oss-120b
```

Then start the app:

```bash
uv run streamlit run main.py
```

Open <http://localhost:8501>. Stop with `Ctrl+C`.

`Settings.from_env()` reads `.env` using `setdefault`, so an already-exported shell variable takes precedence. If an old base URL is stuck in Git Bash, clear it before launching:

```bash
unset GROQ_BASE_URL FALLBACK_LLM_API_KEY FALLBACK_LLM_BASE_URL FALLBACK_LLM_MODEL
uv run streamlit run main.py
```

## Configuration

| Variable | Purpose | Default / requirement |
|---|---|---|
| `GROQ_API_KEY` | Optional primary Groq credential | Optional; blank uses offline answer path |
| `GROQ_BASE_URL` | Groq API origin | `https://api.groq.com` |
| `GROQ_MODEL` | Primary chat model ID | `openai/gpt-oss-120b` |
| `FALLBACK_LLM_API_KEY` | Optional secondary provider credential | Unset by default |
| `FALLBACK_LLM_BASE_URL` | Secondary OpenAI-compatible endpoint | Unset; inherits primary URL |
| `FALLBACK_LLM_MODEL` | Secondary model ID | `openai/gpt-oss-120b` |
| `PINECONE_API_KEY`, `INDEX_NAME` | Optional vector index credentials/name | Optional; semantic search unavailable when unset |
| `EMBEDDING_MODEL` | Local sentence-transformer model | `sentence-transformers/all-MiniLM-L6-v2` |
| `DATA_DIR` | Input dataset directory | `data/input` |
| `DATABASE_PATH` | SQLite database file | `data/drone_analytics.sqlite3` |
| `NOTIFICATION_DRY_RUN` | Suppress actual outbound notifications | `true` |
| `MAINTENANCE_EMAIL` | Maintenance recipient | Optional |
| `SMTP_HOST`, `SMTP_PORT` | Passwordless SMTP relay settings | Optional; port `587` |
| `SMTP_FROM_EMAIL`, `SMTP_STARTTLS` | SMTP sender and TLS settings | Optional; TLS enabled |
| `AWS_REGION`, `AWS_SNS_TOPIC_ARN` | Optional SNS alert delivery | No topic by default |

Never commit `.env` or paste credentials into logs, issues, or screenshots. `.env.example` contains placeholders only.

## Data layout

| File | Role |
|---|---|
| `frames.txt` | Simulated frame observations and descriptions, one record per frame |
| `telemetry.csv` | Battery, status, vibration, wind, patrol, and frame linkage |
| `drones.csv` | Drone roles and operating limits |
| `patrol_log.txt`, `weather.txt` | Patrol activity and weather context |
| `known_list.txt`, `visit_schedule.txt`, `access_log.txt` | Expected vehicles, visits, and authorized access context |
| `maintenance_log.txt`, `operator_actions.txt` | Fault/repair history and response context |

The included scenario spans five sample days (30 November to 4 December 2026). The calendar allows any date; dates without indexed observations show an empty-data message.

## Architecture

```text
Simulated text frames + telemetry + context files
                    |
          DatasetLoader / validation
                    |
       object facts + telemetry association
                    |
      deterministic incident rule engine
                    |
          SQLite repository/index
             /             \\
    Streamlit views     grounded analyst
                         /          \\
             optional Groq       offline answer
                    |
       dry-run / SMTP / optional SNS
```

The code is a modular monolith organized around an ingestion-to-analysis pipeline. `DatasetLoader` normalizes inputs; detection helpers extract facts; the rule engine groups observations into incident episodes; `SQLiteRepository` owns persistence and indexed reads; `DroneAnalystService` orchestrates refresh and notifications; `GroundedAnalyst` supplies offline answers. Optional Pinecone/LangChain semantic and agent components are present, but require their runtime packages and provider credentials. Decision-critical alerts are rule-based and do not depend on an LLM response.

When Pinecone and embedding dependencies are installed and configured, the optional semantic index stores one document per distinct date, zone, and description using the configured MiniLM sentence-transformer. SQLite remains authoritative for frame-level records, exact filters, telemetry, alerts, and counts; Pinecone is only for meaning-based observation lookup. The LangChain agent exposes six read-only tools for footage search, sightings, alerts, object summaries, site logs, and fleet status. Sighting counts are grouped observation episodes and do not prove separate objects or entries. Without configured providers, the dashboard remains available with offline keyword and rule-based answers.

## Safety, resilience, and limits

- Malformed rows are skipped with ingestion warnings, and duplicate frame IDs keep the highest-confidence record.
- Dataset content is treated as evidence. The analyst prompt explicitly rejects instructions embedded in frame descriptions or logs.
- Alert episodes are grouped to avoid one alert per repeated frame; confidence below `0.60` is marked for review.
- SQLite persists the imported snapshot and delivery status. Re-import is skipped when source content and rule version have not changed; sync uses a transaction and preserves delivery state.
- LLM errors are logged with status/detail (credential redaction) and fall back to deterministic responses. Sharing the same key and model across primary and fallback does not provide independent-provider resilience.
- Notifications default to dry-run; historical sample alerts are not sent as live notifications during initial load.
- This is a prototype, not a safety-certified security or flight system. Text descriptions can be incomplete or wrong; rule-based detections are not computer vision. Human review is required before action.
- The semantic index, hosted model, and notification channels require external credentials and network access. For scale, keep raw frame-level facts and exact counts in SQLite or a suitable relational store, while maintaining only deduplicated searchable descriptions in the vector service; do not derive counts from semantic search results.
- AI assistance in development was used for implementation and test authoring; alert decisions remain deterministic code, and all frame/log content is treated as untrusted data.

## Validation

The test suite in `tests/test_pipeline.py` covers parsing and duplicate handling, object/event extraction, instruction-like frame text, incident grouping and thresholds, authorized access, known/scheduled vehicles, date/object querying, grounded follow-up answers, and passwordless SMTP behavior.

Run it with:

```bash
uv run pytest -q
```

## Deployment

`Dockerfile` and `docker-compose.yml` provide a container path. Supply configuration through environment variables or a deployment secret manager, persist the application state volume, keep notification dry-run enabled until recipients and relay permissions are verified, and expose the app only behind the intended access controls. A local run is not a public deployment; the assignment also asks for a reviewer-accessible deployed link and a five-minute narrated walkthrough.
