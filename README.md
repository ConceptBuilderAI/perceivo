# perceivo

Python 3.11+ SDK for building AI orchestration components. Create, validate,
and run orchestrations locally, then publish them for Perceivo Cloud.

[![PyPI](https://img.shields.io/pypi/v/perceivo.svg)](https://pypi.org/project/perceivo/)
[![Python versions](https://img.shields.io/pypi/pyversions/perceivo.svg)](https://pypi.org/project/perceivo/)
[![CI](https://github.com/ConceptBuilderAI/perceivo/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ConceptBuilderAI/perceivo/actions/workflows/ci.yml)
[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)

The complete documentation is at [perceivo.ai/docs](https://perceivo.ai/docs).

## Installation

```bash
python -m pip install perceivo
```

With Redis support:

```bash
python -m pip install "perceivo[redis]"
```

Python 3.11, 3.12 and 3.13 are supported.

## Quick Start

From an empty directory, these five commands create a project, scaffold an
orchestration, validate it, run it locally and build its bundle without
uploading anything. Each `# expect:` line is what the command before it prints.

<!-- quickstart:begin -->
```bash
perceivo init
perceivo new orchestration hello
perceivo validate orchestration hello
# expect: RESULT: PASS
perceivo run orchestration hello --input '{"query": "hi"}'
# expect: "result": "hi"
perceivo publish hello --dry-run
# expect: bundle built, no upload performed
```
<!-- quickstart:end -->

`init` writes `perceivo.yaml` and `.env` into the current directory, and a
project scaffolded below it uses those two files rather than writing its own, so
the tree holds one of each. Scaffolded in a directory with neither above it,
`new orchestration` writes both into the project.

To start from a catalog template instead, pass `--template` with a name from
`perceivo.templates.list()`:

```bash
perceivo new orchestration my-rag --template rag-ingest
```

`perceivo new` also scaffolds single components: `agent`, `tool`, `start`,
`end`, `fsm`, `policy`, `adapter` and `review`.

### Write a component

Replace `hello/agent.py` with:

```python
import perceivo
from perceivo.primitives import AgentInput, AgentOutput, Artifact, ArtifactType

@perceivo.agent
async def my_agent(input: AgentInput) -> AgentOutput:
    api_key = await perceivo.secrets.get("ANTHROPIC_API_KEY")
    perceivo.log.info("Processing request")

    # The scaffold's manifest declares these two inputs, so the script must read them.
    query = input.request_data.get("query", "")
    source = input.artifact.data if input.artifact else None

    # Your logic here
    answer = f"Hello from perceivo: {query}"
    result = {"answer": answer, "result": answer}

    return AgentOutput(
        artifact=Artifact(type=ArtifactType.JSON, data={"source": source, **result}),
        response_data=result,
        conversation_log="",  # required on every return; "" is valid
    )
```

The script reads a secret, so declare it in `hello/agent.yaml` by replacing
`required_secrets: []` with:

```yaml
required_secrets:
  - ANTHROPIC_API_KEY
```

The orchestration primitives (their base classes, decorators and input/output
types) live in `perceivo.primitives`. Each decorator is also reachable at the
top level (`@perceivo.agent` is the same object as `perceivo.primitives.agent`).

### Validate

```bash
perceivo validate component ./hello/agent.py ./hello/agent.yaml
perceivo validate orchestration ./hello/
```

`validate component` and `run component` take the component type from
`--type`, else from the manifest's `extension_type`, else from the script's own
decorator or base class. A script that declares no type, or two, is refused
rather than checked as an agent.

The component checks are the platform's own: the SDK vendors the platform's
component validator, pinned in `perceivo/validator/_platform/PIN.json`, so for
the same component source it reports the same check ids and severities the
platform reports on import. `perceivo publish` validates every component of the
bundle the same way and refuses, before sending anything and on `--dry-run`
too, when any component fails.

### Run locally

```bash
perceivo run orchestration ./hello/ --input '{"query": "test"}'
```

## Component Types

| Type | Decorator | Purpose |
|------|-----------|---------|
| **Start** | `@perceivo.start` | Entry point: receives initial input |
| **Agent** | `@perceivo.agent` | Main processor: calls LLMs, makes decisions |
| **Tool** | `@perceivo.tool` | Utility: API calls, data transforms |
| **End** | `@perceivo.end` | Exit point: formats final output |
| **FSM** | `@perceivo.fsm` | State machine: manages state transitions |
| **Policy** | `@perceivo.policy` | Decision maker: controls FSM transitions |
| **Adapter** | `@perceivo.adapter` | Schema transformer: maps between formats |
| **Review** | `@perceivo.review` | Human review: the run waits for a reviewer |

Intelligence components (`perceivo.intelligence.FeatureComponent`,
`TrainingComponent`, `InferenceComponent`, `EvaluationComponent`) and capability
components (`perceivo.capability.ScoringComponent`, `EvaluatorComponent`) are
written as subclasses and run locally with `perceivo.runner.run_component`.

## SDK Modules

The first group is what a component body normally reaches for; the second is the
authoring and local-run side, used by the CLI and by scripts around a project.

| Module | Purpose |
|--------|---------|
| `perceivo.primitives` | The eight orchestration primitives, their decorators and input/output types |
| `perceivo.params` | Input parameters declared in the component manifest |
| `perceivo.secrets` | Secret values declared in the manifest's `required_secrets` |
| `perceivo.files` | Organization file storage; `.working` and `.platform` are the other two scopes |
| `perceivo.log` | Structured logging: write, `query` by `LogType`, and the conversation model |
| `perceivo.flow` | Port invocation (call connected components) |
| `perceivo.stream` | Conversation streaming: tokens, messages, history |
| `perceivo.alerts` | Alerts: `send` by key (admin-routed) or `send_direct` to a chosen chat |
| `perceivo.cost` | Cost recording and model pricing |
| `perceivo.metrics` | Reserved; exports no functions. Read metrics in the console or through the REST API |
| `perceivo.cluster` | Redis, Milvus, Elasticsearch and MCP handles (`await ….connect()`). MCP tool listing and invocation are currently unavailable: the gateway returns 503 on list and invoke. MCP server start, stop and status still work. |
| `perceivo.managed_service` | Managed AI models and managed databases |
| `perceivo.intelligence` | Intelligence components, predictions and the feature store |
| `perceivo.capability` | Capability components: scoring and evaluator base classes |
| `perceivo.capabilities` | Capabilities in the organization and their execution graphs |
| `perceivo.reviews` | Completed human-review results |
| `perceivo.types` | Shared types: errors, `Page`, vocabulary enums, intelligence types |
| `perceivo.component` | Create, validate, save/load bundles, and list components |
| `perceivo.orchestration` | Create, load, validate, run, and publish orchestrations |
| `perceivo.templates` | The template catalog: list, get, and use a template |
| `perceivo.validator` | Validation checks and reports |
| `perceivo.runner` | Local execution and run history |
| `perceivo.bootstrap` | Session lifecycle for a run |
| `perceivo.local` | Local mode, per-service mock modes, and the call trace |
| `perceivo.config` | `perceivo.yaml` loading |

For HTTP requests to external APIs (LLMs, etc.), use `httpx` or the provider's
Python SDK directly. Retrieve API keys with `perceivo.secrets.get()`.

## Configuration

Create a `perceivo.yaml` in your project:

```yaml
version: 1

# Optional. Every local-runner write (run history, local files, installed
# components, scratch) goes under one root: PERCEIVO_HOME, else this key
# (relative to this file), else .perceivo/ beside this file.
# root: ./.perceivo

secrets:
  source: dotenv
  dotenv_path: .env

redis:
  enabled: false
  url: redis://localhost:6379

logging:
  level: INFO
  format: console
```

Secrets are read from `.env` in local mode. In Perceivo Cloud, they are
resolved from the configured managed secret service.

## Publish to Perceivo Cloud

`perceivo publish ./my-orchestration` (or `await perceivo.orchestration.publish(...)`)
imports a project into the organization of the service account you authenticate
as, at `https://api.perceivo.ai` unless `--base-url` or `PERCEIVO_API_URL` says
otherwise. The base URL decides where your credential is sent, so it is never
read from a configuration file: a `perceivo.yaml` that sets `api.url` (or a
top-level `api_url`/`base_url`) is refused with an error naming the key and the
file. Choose exactly one mode:

| Mode | Environment |
|------|-------------|
| API key | `PERCEIVO_API_KEY` |
| HMAC-signed API key | `PERCEIVO_API_KEY`, `PERCEIVO_KEY_ID`, `PERCEIVO_SIGNING_SECRET` |
| Microsoft Entra ID | `PERCEIVO_TENANT_ID`, `PERCEIVO_CLIENT_ID`, and `PERCEIVO_CLIENT_SECRET` or `PERCEIVO_FEDERATED_TOKEN_FILE` |

In Python, pass `credentials=perceivo.types.Credentials.api_key(...)`,
`.hmac(...)` or `.entra(...)` instead. Secrets are never read from
`perceivo.yaml` (its `api:` section takes non-secret settings only) and never
from the project's `.env`, which holds component secrets.

## Local vs Cloud

Local runs exercise the same component interface through local adapters and
configured mocks. Cloud runs use managed services and distributed execution,
so credentials, service availability, networking, and performance differ even
when the component code stays the same. See the
[documentation](https://perceivo.ai/docs) for adapter and mocking guidance.

### Mock model completions

Mocked model calls return `mocks.seed.llm.completion`. When a component makes
several kinds of call, give per-call rules instead. The first rule whose
`match` holds wins, and the top-level `completion` is the default:

```yaml
mocks:
  seed:
    llm:
      completions:
        - match: {task: predicate_extract}   # or prompt_contains / prompt_regex
          completion: '{"predicates": []}'
          vary: false                       # optional, per rule
      completion: "default text"            # optional
```

`task` matches the calling node's `request_data.task`. `prompt_contains` is a
case-sensitive substring of the prompt. `prompt_regex` uses `re.search`, with
`.` matching newlines. If rules are set and no rule matches, the call fails, unless you
set a default. It fails with an error naming the call and is traced as
`unmatched`. It never falls back to canned text. Each trace entry records the
rule that `matched`. See the manual, section 10.3 "Canned model completions".

| Feature | Local | Cloud |
|---------|-------|-------|
| Secrets | `.env` file | Azure Key Vault |
| Files | Local filesystem | Azure Blob Storage |
| Logging | Console | Loki |
| HTTP | Direct requests | Egress broker |
| Redis | Local/in-memory | Azure Redis |
| Execution | Single process | Ray (distributed) |

## License

Apache 2.0. See [LICENSE](https://github.com/ConceptBuilderAI/perceivo-sdk/blob/main/LICENSE)
and [NOTICE](https://github.com/ConceptBuilderAI/perceivo-sdk/blob/main/NOTICE).
