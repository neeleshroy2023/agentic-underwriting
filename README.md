# Agentic Underwriting

[![CI](https://github.com/neeleshroy2023/agentic-underwriting/actions/workflows/tests.yml/badge.svg)](https://github.com/neeleshroy2023/agentic-underwriting/actions/workflows/tests.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![LangGraph](https://img.shields.io/badge/LangGraph-0.2%2B-1C3C3C?logo=langchain&logoColor=white)](https://langchain-ai.github.io/langgraph/)
[![Claude](https://img.shields.io/badge/Claude-Haiku%204.5-D97757?logo=anthropic&logoColor=white)](https://www.anthropic.com/claude/haiku)
[![AWS Lambda](https://img.shields.io/badge/AWS-Lambda-FF9900?logo=awslambda&logoColor=white)](https://aws.amazon.com/lambda/)
[![DynamoDB](https://img.shields.io/badge/AWS-DynamoDB-4053D6?logo=amazondynamodb&logoColor=white)](https://aws.amazon.com/dynamodb/)
[![SAM](https://img.shields.io/badge/AWS-SAM-FF4F8B?logo=amazonaws&logoColor=white)](https://aws.amazon.com/serverless/sam/)
[![Pydantic](https://img.shields.io/badge/Pydantic-v2-E92063?logo=pydantic&logoColor=white)](https://docs.pydantic.dev/)
[![Tests](https://img.shields.io/badge/tests-pytest%20%2B%20moto-0A9EDC?logo=pytest&logoColor=white)](https://docs.pytest.org/)

Multi-step LangGraph agent that ingests an insurance submission, extracts required fields with Claude Haiku 4.5, evaluates appetite rules, and routes to a triage queue. Pauses for a human underwriter at two gates (low-confidence extraction, borderline appetite) and resumes from a DynamoDB checkpoint via SQS.

## Try it (live deployment for reviewers)

A live instance is deployed on AWS for hands-on testing. No setup required — just `curl`.

**Base URL:** Please email me for the API Gateway BASE_URL - neeleshroy.2020@gmail.com

### What you are exercising

Each request walks a 5-node LangGraph (`ingest → extract → validate → appetite → triage`), with Claude Haiku 4.5 calls at `extract` and `triage`. Pause points use LangGraph `interrupt()` — state is checkpointed to DynamoDB (custom `BaseCheckpointSaver` over a single table) so the graph can be resumed from a different Lambda invocation triggered by SQS.

### Notes for reviewers

- Submission IDs are idempotent — reuse one and you'll see the original result, not a re-run.
- Tests covering the happy path, OUT verdict, and HITL pause/resume live in `tests/` and run with `pytest -q` (uses `moto`, no AWS creds needed).
- The deployment may be torn down after the review window. If a URL returns DNS errors, the stack has been removed — see the **Deploy to AWS** section below to redeploy your own copy.

### 1. Happy path — clean submission, runs end-to-end

```bash
curl -s -X POST <BASE_URL> \
  -H 'content-type: application/json' \
  -d '{
    "submission_id": "demo-happy-001",
    "insured_name": "Acme Roofing",
    "broker": "BrokerCo",
    "lob": "property",
    "naics": "23816",
    "state": "CA",
    "tiv": 4500000,
    "requested_limit": 10000000,
    "prior_loss_ratio": 0.25,
    "effective_date": "2026-06-01"
  }' | jq
```

Expected: `HTTP 200`, `status: "DONE"`, `appetite.verdict: "IN"`, `triage.queue: "fast_track"`.

### 2. Out of appetite — declined automatically

```bash
curl -s -X POST <BASE_URL> \
  -H 'content-type: application/json' \
  -d '{
    "submission_id": "demo-out-001",
    "insured_name": "OOS Customer",
    "broker": "BrokerCo",
    "lob": "property",
    "naics": "23816",
    "state": "WY",
    "tiv": 4500000,
    "requested_limit": 10000000,
    "prior_loss_ratio": 0.25,
    "effective_date": "2026-06-01"
  }' | jq
```

Expected: `HTTP 200`, `appetite.verdict: "OUT"`, `triage.queue: "decline"`.

### 3. Human-in-the-loop — borderline appetite pauses the graph

```bash
curl -s -X POST <BASE_URL> \
  -H 'content-type: application/json' \
  -d '{
    "submission_id": "demo-hitl-001",
    "insured_name": "Risky Roofing",
    "broker": "BrokerCo",
    "lob": "property",
    "naics": "23816",
    "state": "CA",
    "tiv": 4500000,
    "requested_limit": 10000000,
    "prior_loss_ratio": 0.60,
    "effective_date": "2026-06-01"
  }' | jq
```

Expected: `HTTP 202`, `status: "AWAITING_HUMAN"`, `interrupt.gate: "borderline_appetite"`. The graph is paused; its state lives in DynamoDB.

Now resume by posting an underwriter decision. This publishes to SQS; the resume Lambda reloads the checkpoint and continues from where it paused:

```bash
curl -s -X POST <BASE_URL>/demo-hitl-001/resolve \
  -H 'content-type: application/json' \
  -d '{
    "gate": "borderline_appetite",
    "override_verdict": "IN",
    "notes": "underwriter approved, known account"
  }' | jq
```

Expected: `HTTP 202`, `status: "queued"`. Wait ~5 seconds for the resume Lambda to process the SQS message, then submit a fresh request with a *new* `submission_id` if you want to see another full run — the resumed run completes asynchronously and updates its own DynamoDB row to `status=DONE`.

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
events/                # Sample event payloads for `sam local invoke`
.github/workflows/     # GitHub Actions CI (pytest on push / PR)
.env.example           # Documented runtime env vars
.python-version        # 3.11 (for pyenv users)
LICENSE                # MIT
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

## License

[MIT](LICENSE) © Neelesh Roy
