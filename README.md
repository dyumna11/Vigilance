# Vigilance

> **Simulation Notice:** Vigilance is a simulation built exclusively on synthetic data. It is not a real emergency dispatch system, not a substitute for emergency services, and its protocol notes are demo content only (not medical or operational advice).

Vigilance is an AI-assisted winter mountain emergency coordination prototype for a district control room. During a severe mountain winter storm, it helps duty officers turn floods of Hindi, English, and Hinglish distress messages into structured incidents, prioritize scarce resources across cascading emergencies, enforce written Cedar policy guardrails, and require human supervisor approval for high-risk actions like dispatching the district's sole helicopter.

## Repository Layout

- `backend/` — Python 3.12+ backend modules (models, deterministic synthetic data generators, local/AWS DynamoDB abstraction, seeding CLI)
- `infra/` — AWS SAM template (`template.yaml`) defining the DynamoDB tables (`us-east-1`, on-demand billing, tagged `project=vigilance`)
- `data/` — Generated deterministic synthetic dataset (`district_graph.json`, `roads.json`, `resources.json`, `shelters.json`, `protocols.json`, `messages.json`)
- `web/` — Control-room dashboard (placeholder for upcoming frontend work)
- `tests/` — Pytest suite validating synthetic data integrity, helicopter conflict invariants, shelter reserves, seed script, and SAM template structure

## Data Model (DynamoDB Tables)

Defined in [`infra/template.yaml`](infra/template.yaml) with `PAY_PER_REQUEST` (on-demand) billing and `project=vigilance` tags:

1. `Incidents` (`id`) — Structured emergencies parsed from incoming distress messages
2. `Resources` (`id`) — Dispatchable assets (1 helicopter with weather window, ambulances, snow-clearing teams, avalanche rescue teams, medical teams, generators, supply convoys, rescue vehicles)
3. `Assignments` (`id`) — Resource-to-incident allocations and supervisor approval state
4. `Roads` (`id`) — District road network edges (`from_village`, `to_village`, `status`, `alt_mode`)
5. `Shelters` (`id`) — Relief shelter capacity, stock levels, and positive minimum reserves
6. `Protocols` (`id`) — Synthetic demo guidance notes (marked as demo content, not medical advice)
7. `AuditLog` (`id`) — Record of system events, agent proposals, Cedar decisions, and blocks

## Local Setup & Commands

Generate synthetic data and seed the local in-memory DynamoDB snapshot (`data/local_dynamodb_state.json`):

```bash
python -m backend.generate_data
python -m backend.seed
```

To seed into AWS DynamoDB in `us-east-1` (only after deploying the SAM stack and confirming resources):

```bash
python -m backend.seed --aws --table-prefix vigilance
```

Run the test suite locally:

```bash
pytest -v
```

## Limits & Disclaimers

- **Simulation only:** All villages, shelters, roads, resources, and distress messages are synthetic.
- **No autonomous dispatch:** Guardrails are enforced by explicit rules and conditional database writes; high-risk actions require human supervisor approval.
- **Demo content:** Protocol notes are fictionalized summaries for simulation purposes only and are not medical or operational advice.
