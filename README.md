# Vigilance

> **Simulation Notice:** Vigilance is a simulation built exclusively on synthetic data. It is not a real emergency dispatch system, not a substitute for emergency services, and its protocol notes are demo content only (not medical or operational advice).

Vigilance is an AI-assisted winter mountain emergency coordination prototype for a district control room. During a severe mountain winter storm, it helps duty officers turn floods of Hindi, English, and Hinglish distress messages into structured incidents, prioritize scarce resources across cascading emergencies, enforce written Cedar policy guardrails, and require human supervisor approval for high-risk actions like dispatching the district's sole helicopter.

## Architecture

```mermaid
flowchart LR
    UI["React + Vite Control Room (web/ / Amplify Hosting)"] -->|HTTPS JSON / 2s Poll| APIGW["API Gateway (us-east-1, 5 rps / 10 burst)"]
    APIGW --> L_SURGE["Lambda: /surge (256MB, Py3.12)"]
    APIGW --> L_READ["Lambdas: /incidents, /resources, /audit"]
    APIGW --> L_GUARD["Lambdas: /guard, /approve"]

    L_SURGE --> AGENT["Strands Agent (5 Tools) + Replan Loop"]
    AGENT --> PROVIDER["VigilanceModelProvider (Default: REPLAY Cache; Live Bedrock Gated)"]
    AGENT --> GUARD["Cedar Guard (policies/vigilance.cedar)"]
    L_GUARD --> GUARD

    GUARD --> DDB["7 On-Demand DynamoDB Tables (PAY_PER_REQUEST, tag: project=vigilance)"]
    L_READ --> DDB
```

- **Local Development Mode:** [`backend/local_server.py`](backend/local_server.py) wraps the exact six Lambda handlers in [`backend/handlers.py`](backend/handlers.py) over the in-memory DynamoDB store (`InMemoryDynamoStore`) and serves `/district-graph`, `/shelters` (`forecast_supply`), and `/protocols` (`get_protocol`) for the React dashboard.
- **No Heavy Infrastructure:** No VPC, NAT Gateway, OpenSearch, or SageMaker resources are used anywhere in the stack.

## Repository Layout

- `backend/` — Python 3.12+ modules: models, deterministic synthetic data generator, local/AWS DynamoDB store, seeding CLI, Cedar policy evaluator, guard & supervisor approval workflow, Strands agent & replay provider, `operations.py` (`forecast_supply`, `get_protocol`), and `local_server.py`
- `policies/` — Written Cedar policies (`vigilance.cedar`) and JSON schema (`vigilance.cedarschema.json`)
- `infra/` — AWS SAM template (`template.yaml`) defining 7 on-demand DynamoDB tables, throttled API Gateway, and 6 Lambda functions (`us-east-1`, tagged `project=vigilance`)
- `data/` — Deterministic synthetic dataset (`seed=42`: 12 villages, 16 roads, 3 shelters, 16 resources, 6 demo protocols, 50 mixed-language distress messages, and 108-entry `replay_cache.json`)
- `web/` — React + TypeScript + Vite control-room dashboard (`RoadGraphSvg`, `IncidentsPanel`, `SupervisorApprovalPanel`, `ResourcesAndSheltersPanel`, `AuditLogPanel`)
- `amplify.yml` — AWS Amplify Hosting build spec targeting `web/` (prepared, not deployed until explicitly approved)
- `tests/` — Pytest suite covering foundation invariants, Cedar policies, concurrency, Strands agent/API, and Prompt 4 operations

## Data Model (DynamoDB Tables)

Defined in [`infra/template.yaml`](infra/template.yaml) with `PAY_PER_REQUEST` (on-demand) billing and `project=vigilance` tags:

1. `Incidents` (`id`) — Structured emergencies parsed from incoming distress messages
2. `Resources` (`id`) — Dispatchable assets (1 helicopter `RES-HEL-01` with 35-min weather window, ambulances, snow-clearing teams, avalanche rescue teams, medical teams, generators, supply convoys, rescue vehicles)
3. `Assignments` (`id`) — Resource-to-incident allocations and supervisor approval state
4. `Roads` (`id`) — District road network edges (`from`, `to`, `status`, `alt_mode`)
5. `Shelters` (`id`) — Relief shelter capacity, stock levels, and positive minimum reserves
6. `Protocols` (`id`) — Synthetic demo guidance notes (marked as demo content, not medical advice)
7. `AuditLog` (`id`) — Record of system events, agent proposals, Cedar decisions, and blocks

## Demo & Video Plan (2–3 Minutes)

1. **Control-Room Baseline (0:00–0:25):** Show the persistent **Simulation Only (Synthetic Data)** banner, `MODE: REPLAY (No Live Bedrock)` indicator, 2-second auto-refresh toggle, 12-village / 16-road SVG network graph, and `SHL-02` (Gaurikund Community Shelter) **Low supply warning** computed by `forecast_supply`.
2. **Simulate Surge in Replay Mode (0:25–0:55):** Click **Simulate Surge (REPLAY)** (`POST /surge` with `{"mode": "replay"}`). Show all 50 mixed English/Hindi/Hinglish messages parsed into incidents with zero live Bedrock calls.
3. **Helicopter Conflict, Cedar Block & Replanning (0:55–1:35):** Highlight `INC-MSG-001` (Surya Top avalanche, 20 min flight) queued in **Supervisor Approvals** (`pending_approval`) while `INC-MSG-002` (Meghdoot Valley hypothermia, 22 min flight) hits `HELI_CRITICAL_AND_WEATHER_WINDOW` and `NO_BLOCKED_ROAD_DISPATCH` across 3 replan attempts before escalating to `human_review`.
4. **Protocol-Based Explanation (1:35–2:00):** Select `INC-MSG-001` to display `"Decision based on: Avalanche Burial Survival Window"` loaded via `get_protocol`, including the demo-only non-medical disclaimer and original distress text.
5. **Supervisor Approval & Audit Trail (2:00–2:30):** Click **Approve Helicopter Dispatch** (`POST /approve`), verify `RES-HEL-01` transitions to `assigned` on the resource table and road graph, and filter the **Cedar Guard Audit Log** (`ALLOW`, `DENY`, `ESCALATED`).

## Local Setup & Commands

### 1. Backend Environment & Data Seed
```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install fastapi uvicorn python-multipart faster-whisper  # needed for local HTTP server & Whisper STT

python -m backend.generate_data
python -m backend.seed
```

### 1b. Local Whisper (`faster-whisper`) & Ollama Setup (Voice Intake)

The **CALL FOR HELP** page records browser audio via `MediaRecorder` (`WebM/Opus`), transcribes locally with `faster-whisper` via `POST /transcribe`, and translates + extracts structured fields via local **Ollama** (`POST /translate`), followed by caller verification before triage (`POST /voice-intake`). Browser Web Speech API remains available as a fallback.

1. **Whisper (`faster-whisper`) model download:**
   - Default model: `WHISPER_MODEL_SIZE=small` (`int8` on CPU; bundled `PyAV` decodes WebM/Opus without requiring an external `ffmpeg` binary).
   - On first `/transcribe` call, `faster-whisper` downloads the CTranslate2 model from Hugging Face (`Systran/faster-whisper-small`, ~460–500 MB) into `~/.cache/huggingface/hub/`.
   - To pre-download or use a smaller/larger model:
     ```bash
     export WHISPER_MODEL_SIZE=small   # options: tiny (~75 MB), base (~145 MB), small (~485 MB), medium (~1.5 GB)
     export WHISPER_DEVICE=cpu         # or cuda
     export WHISPER_COMPUTE_TYPE=int8  # int8 recommended for CPU
     ```
2. **Ollama installation & model download (for English translation & incident extraction):**
   ```bash
   # Install Ollama (macOS/Linux): https://ollama.com/download
   ollama serve
   # Pull a multilingual instruction model (recommended: gemma2:2b, qwen2.5:3b, or llama3.2:1b)
   ollama pull qwen2.5:3b
   ```
   - Optional environment variables: `OLLAMA_BASE_URL=http://127.0.0.1:11434`, `OLLAMA_MODEL=qwen2.5:3b`, `OLLAMA_TIMEOUT_SEC=45`.
   - If Ollama is offline, Vigilance transparently reports fallback to the deterministic local lexicon instead of failing silently.
3. **Hardware requirements (approximate):**
   - **Minimum (CPU-only laptop):** 8 GB RAM, ~2 GB free disk (`faster-whisper` `tiny`/`base` + `llama3.2:1b`), 4 CPU cores.
   - **Recommended (smooth Hindi/English/Hinglish accuracy):** 16 GB RAM, ~5 GB free disk (`faster-whisper` `small` int8 ~1–1.5 GB RAM + `qwen2.5:3b` ~2.5–3.5 GB RAM), Apple Silicon or modern 6+ core CPU (or NVIDIA GPU with `WHISPER_DEVICE=cuda` / `float16`).

### 2. Start Local API & Control-Room Dashboard
```bash
# Terminal 1: Local API wrapping backend/handlers.py on http://127.0.0.1:8000
uvicorn backend.local_server:app --host 127.0.0.1 --port 8000

# Terminal 2: React + Vite dashboard on http://127.0.0.1:5173 (proxies /api -> :8000)
cd web
npm ci
npm run dev
```

### 3. Run Tests & Production Build
```bash
# Backend pytest suite (from repo root)
pytest -v

# Frontend Vitest suite and Vite build (from web/)
cd web
npm test
npm run build
```

### 4. AWS Seeding (Only After Explicit Deployment Approval)
```bash
python -m backend.seed --aws --table-prefix vigilance --region us-east-1
```

## Approximate AWS Cost Behaviour

All AWS resources in [`infra/template.yaml`](infra/template.yaml) are serverless/on-demand and configured to stay near `$0` at idle:
- **DynamoDB (7 tables, `PAY_PER_REQUEST`):** `$0` when idle; billed per read/write request unit and tiny seed storage (<1 MB).
- **AWS Lambda (6 functions, 256 MB, ≤30s timeout):** `$0` when idle; Free Tier covers 1M requests + 400,000 GB-seconds/month.
- **API Gateway (REST API, throttled to 5 req/s rate, 10 burst):** `$0` when idle; ~$3.50 per million requests beyond Free Tier; throttling protects credits against accidental loops.
- **Amazon Bedrock (`amazon.nova-lite-v1:0`):** `$0` in `MODEL_MODE=replay` / `mock` (live invocation is explicitly blocked by `VIGILANCE_ALLOW_LIVE_BEDROCK="false"`).
- **AWS Amplify Hosting (when deployed):** Static SPA hosting from `web/dist` (`amplify.yml`), billed minimally by build minutes and GB served after Free Tier.
- **Zero Fixed-Cost Infra:** No VPC, NAT Gateway, OpenSearch, or SageMaker endpoints.

## Teardown Instructions

Before deleting any stack, inspect what exists using read-only commands (dry-run review):

```bash
# 1. Inspect CloudFormation stack & resources without modifying anything
aws cloudformation describe-stacks --stack-name vigilance --region us-east-1
aws cloudformation list-stack-resources --stack-name vigilance --region us-east-1

# 2. Preview any Amplify apps (if deployed)
aws amplify list-apps --region us-east-1

# 3. Preview S3 SAM artifacts / tagged resources
aws resourcegroupstaggingapi get-resources --tag-filters Key=project,Values=vigilance --region us-east-1
```

When ready to tear down a deployed stack (do **not** run until you explicitly intend to delete AWS resources):

```bash
sam delete --stack-name vigilance --region us-east-1
# If an Amplify app was created:
# aws amplify delete-app --app-id <APP_ID> --region us-east-1
```

## Limits & Disclaimers

- **Simulation only:** All villages, shelters, roads, resources, and distress messages are synthetic.
- **No autonomous dispatch:** Guardrails are enforced by explicit Cedar rules and conditional DynamoDB writes; high-risk actions (such as `AssignHelicopter`) require explicit human supervisor approval (`POST /approve`).
- **Demo content:** Protocol notes (`get_protocol`) are fictionalized summaries for simulation purposes only and are not medical or operational advice.
- **Replay mode default:** The dashboard and SAM template default to `MODEL_MODE=replay` with live Bedrock disabled (`VIGILANCE_ALLOW_LIVE_BEDROCK=false`).
- **Deterministic forecasting:** `forecast_supply` is a simple stock / hourly usage-rate calculation on synthetic shelter metrics, not a real logistics or consumption model.
