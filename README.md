# Agentic Underwriting

Multi-step LangGraph agent that ingests an insurance submission, extracts required fields with Claude Haiku 4.5, evaluates appetite rules, and routes to a triage queue. Pauses for a human underwriter at two gates (low-confidence extraction, borderline appetite) and resumes from a DynamoDB checkpoint via SQS.

## Architecture

```
                  ┌──────────────────────────────────────────┐
 POST /submissions│  Ingest Lambda                           │
 ────────────────▶│   LangGraph: ingest → extract → validate │──interrupt──▶ 202 AWAITING_HUMAN
                  │                       → appetite → triage│
                  └──────────┬───────────────────────────────┘
                             │ checkpoints
                             ▼
                       DynamoDB (uw-agent-state)
                             ▲
                             │ resume
 POST /submissions/{id}/resolve ──▶ Resolve Lambda ──▶ SQS (FIFO) ──▶ Resume Lambda
                                                                      └─ Command(resume=…)
```

## Repository layout

```
app/
  schemas.py           # Pydantic: Submission, ExtractedFields, AppetiteRule, decisions
  rules.py             # RULES constant + evaluator (IN / OUT / BORDERLINE)
  llm.py               # Claude Haiku 4.5 wrapper with prompt caching
  checkpoint.py        # DynamoDBSaver — BaseCheckpointSaver over single DDB table
  graph.py             # LangGraph build_graph() with interrupt() at validate + appetite
  runtime.py           # Cached saver + graph singletons
  handlers/
    ingest_handler.py   # API GW POST /submissions
    resolve_handler.py  # API GW POST /submissions/{id}/resolve  → SQS
    resume_handler.py   # SQS-triggered, resumes paused graph
infra/template.yaml    # SAM: API GW, 3 Lambdas, DDB, FIFO SQS + DLQ
tests/                 # pytest + moto
pyproject.toml
```

## Requirements

- Python 3.11+
- AWS credentials (for deploy; tests use moto)
- AWS SAM CLI (for local + deploy)
- Anthropic API key

## Local setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Run tests

```bash
pytest -q
```

Tests stub Claude calls and back DynamoDB with `moto`. No AWS credentials or API key required.

## Run a graph invocation locally (no AWS)

```bash
ANTHROPIC_API_KEY=sk-... python -c "
from langgraph.checkpoint.memory import MemorySaver
from app.graph import build_graph

graph = build_graph(MemorySaver())
result = graph.invoke(
    {'submission': {
        'submission_id': 'demo-1',
        'insured_name': 'Acme Roofing',
        'broker': 'BrokerCo',
        'lob': 'property',
        'naics': '23816',
        'state': 'CA',
        'tiv': 4500000,
        'requested_limit': 10000000,
        'prior_loss_ratio': 0.25,
        'effective_date': '2026-06-01',
    }},
    config={'configurable': {'thread_id': 'demo-1'}},
)
print(result['appetite'])
print(result['triage'])
"
```

## Run via SAM local

Store the Anthropic key in Secrets Manager first, then:

```bash
sam build -t infra/template.yaml
sam local start-api -t infra/template.yaml \
    --parameter-overrides AnthropicSecretArn=arn:aws:secretsmanager:us-east-1:123:secret:anthropic-xyz
```

Submit:

```bash
curl -s -X POST http://localhost:3000/submissions \
    -H 'content-type: application/json' \
    -d '{
        "submission_id": "demo-1",
        "insured_name": "Acme Roofing",
        "broker": "BrokerCo",
        "lob": "property",
        "naics": "23816",
        "state": "CA",
        "tiv": 4500000,
        "requested_limit": 10000000,
        "prior_loss_ratio": 0.25,
        "effective_date": "2026-06-01"
    }'
```

If the graph pauses, resolve the gate:

```bash
curl -s -X POST http://localhost:3000/submissions/demo-1/resolve \
    -H 'content-type: application/json' \
    -d '{
        "gate": "low_confidence",
        "corrected_fields": {
            "insured_name": {"value": "Acme Roofing LLC", "confidence": 0.99}
        }
    }'
```

The resolve handler publishes to SQS. Locally, invoke the resume Lambda manually:

```bash
sam local invoke ResumeFunction -t infra/template.yaml \
    -e events/sqs_resume.json
```

## Deploy to AWS

```bash
sam build -t infra/template.yaml
sam deploy --guided -t infra/template.yaml \
    --parameter-overrides AnthropicSecretArn=<your secret arn>
```

The Secrets Manager secret must be a JSON blob with key `api_key`:

```json
{ "api_key": "sk-ant-..." }
```

Outputs include the API Gateway URL, DDB table name, and SQS URL.

## HITL gates

| Gate | Where | Trigger |
|------|-------|---------|
| `low_confidence` | `validate_node` | Any extracted field confidence < 0.7 |
| `borderline_appetite` | `appetite_node` | Loss ratio between `borderline_loss_ratio` and `loss_ratio_max` |

Resume payload shape: see `HumanResolution` in `app/schemas.py`.

## Appetite rules

Three Pydantic-validated rules in `app/rules.py` (property / gl / cyber). Edit the `RULES` list and redeploy. Each rule checks LOB, NAICS prefix, state allowlist, TIV cap, and loss-ratio bands.

## Models

`LLM_MODEL` env var, default `claude-haiku-4-5-20251001`. The extract and triage prompts use ephemeral prompt caching on the system message so repeated calls reuse cached prefixes.
