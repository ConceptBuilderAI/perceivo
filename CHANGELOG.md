# Changelog

All notable changes to the perceivo SDK are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.0.1] - 2026-11-02

### Breaking changes against 1.0.0

This release is numbered 1.0.1 and it is not compatible with every 1.0.0 program, although
semantic versioning would call for a new major version. Code that ran on 1.0.0 can fail on it
in these ways. Each entry under Changed or Fixed below gives the detail.

- `AgentOutput.conversation_log` was optional and is now a required keyword-only argument, so
  `AgentOutput(artifact=...)` raises `TypeError`. `VAL-AGENT-LOG` is a new check, at error;
  1.0.0 had no such check. `AgentOutput.conversation_log` as a class attribute is gone, and
  `AgentOutput(a, {'k': 1}, 'log', conversation_log='c')` constructs with `artifacts == 'log'`.
- `Edge.kind` defaulted to `"MAINFLOW"` and now has no default. The validator, the bundle
  writer and the local runner refuse an edge with no kind.
- `NodeShell.component_config` is a new field after `config`, so later fields passed by
  position move by one.
- `os.system`, `subprocess.run` and `subprocess.Popen` report as `SEC-CALL` (was
  `SEC-PROCESS`), and `import redis` as `SEC-IMPORT` (was `SEC-REDIS`). Code matching the old
  ids stops matching. `marshal` and `shelve` are newly refused.
- A POLICY allows 0-1 tool ports (was 0-10), and an AGENT's declared out port is refused.
- A REVIEW manifest must state `survey_mode` or `review_mode`.
- A graph node refuses `model_path` in its input. Set it in the node's `config`.
- A local model bundle artifact with an unknown `artifact_type` is refused. 1.0.0 read it as
  a pickle. A UNC path, a local device or NT-prefix form (`\\?\C:`, `\\.\C:`, `\??\C:`) and a URL
  are refused as a model path.
- A count `perceivo validate component` refuses reports as `VAL-PORT-RULES` (was `PORT-RULE`).
- The local mock trace records a request's method and host only, not its URL.
- The bundle writer no longer turns a MAINFLOW edge from an AGENT or FSM declared out port into
  `config.mainflow_target_node_ref`; the edge is kept and refused (`VAL-MAINFLOW-OUT-001`).
- The sequential executor template raises `UnwiredStateError` for a state with no connection.
- `perceivo publish --dry-run` refuses a `perceivo.yaml` that sets `api.url`, as a real publish
  does.

The published 1.0.0 validator passed each of these, and this release refuses them
(measured, one component or graph per rule):

- `VAL-BASE` is an error (was a warning): a plain class, an indirect base or an aliased base.
- A component's contract must be true: `VAL-CONTRACT-ARTIFACT` (a missing artifact type, or one
  declared and not used), `VAL-CONTRACT-EMPTY`, `VAL-CONTRACT-UNDECLARED`, `VAL-CONTRACT-DATA`,
  `VAL-CONTRACT-PARAM` and `VAL-CONTRACT-SECRET`. A bare `input_ports` manifest now fails.
- `VAL-FLOW` (an undeclared invoke), `VAL-PORT-UNUSED`, and `VAL-PORTS` for a duplicate port name.
- `VAL-RETURN`: no return, a dict, the wrong constructor, or `out = ...; return out`.
- `VAL-UNREACHABLE`, `SEC-CALL` on `open(..., "w")`, `VAL-INPUT-ATTR`, `VAL-UNDEFINED-MODULE` and
  `VAL-RETIRED-NAME`.
- An ADAPTER may not have state ports (`VAL-PORT-RULES`).
- A FEATURE, TRAINING or INFERENCE manifest needs `contract:` and `artifacts:` (`VAL-CONTRACT`,
  `VAL-ARTIFACTS`).
- `ORCH-CONN` uses a tighter connection matrix, so an AGENT to AGENT connection that passed now
  fails. See `perceivo/validator/_orchestration/_constants.py`.
- Renamed: `VAL-ENTRY` to `VAL-ENTRY-CLASS`, `VAL-SCRIPT` to `VAL-SCRIPT-EMPTY`, `VAL-ASYNC` to
  `VAL-DECORATOR`. `SEC-IMPORT-002` is gone.
- A component with no stated type reports `VAL-TYPE` and stops there.
- A graph naming a missing script is refused (`VAL-SCRIPT-MISSING-001`). 1.0.0 validated it, and
  the run passed the input through silently. An ORCHESTRATION node, and a REVIEW with its manifest,
  do not need the file. Two nodes sharing an id are refused (`ORCH-NODE-ID-NNN`).

The 1.0.0 test suite, run against this release, also found these:

- `Orchestration.add_node(name, "AGENT")` and `perceivo new agent` no longer create an `output`
  port. Reading that port, or `add_edge(a, b, source_port="output")`, raises `ValueError: Node 'a'
  has no port named 'output'`. `add_edge(a, b)` still works.
- The library `generic-start` declares `prompt` and `max_length` as required and the local runner
  enforces them. A graph using `add_library_endpoints()` with other input fails with `Input does
  not match START ... unknown key(s)`.
- `perceivo new review` writes only the manifest, with no script, and its port's `request_data` is
  `content` instead of the five review handler keys.
- A REVIEW script no longer runs locally. With `review_mode: continue`, 1.0.0 returned the script's
  output; this release returns `{review_request_id, review_status: pending, review_mode}` and the
  script's logic does not run.
- A MAINFLOW edge from the `in` port of an AGENT is refused (`ORCH-DIR-001`, `ORCH-MULTI-001`). Use
  `add_edge(agent, next)` or `config.mainflow_target_node_ref`.
- `run_orchestration` on a project that cannot compile returns a failed `ExecutionResult`; it raised
  `ConfigurationError`. Code catching the exception no longer catches it.

Accepted now where 1.0.0 refused: a TOOL continuing the mainflow through
`config.mainflow_target_node_ref` validates.

Against the `v1.0.0` git tag, which predates the published wheel, the keyword form of
`validate_component` and further manifest checks (`MAN-PORTS`, `VAL-UNVERIFIABLE-MANIFEST`) also
differ.

### Added

- **`perceivo validate orchestration --bindable-secret NAME`.** Names a secret
  your bind stage fills after import (repeatable). A node that declares the
  secret in `secret_bindings.declarations` and leaves its binding key present
  and `null` is then not reported as `ORCH-SECRET-001`, matching the
  platform's seed gate. An absent binding key, an undeclared name, or a name
  not passed is still an error. Without the option nothing changes.

### Changed

- **A REVIEW manifest must state `survey_mode` or `review_mode`.** One with neither
  validated as clean on 1.0.0 and was then refused at create. The validator now
  refuses it (`VAL-REVIEW-MODE-*`).
- **The validator accepts the `array` artifact type.** A declared `array` type no
  longer reports as unknown. An array artifact's content must be a list of `text`,
  `json` or `file` elements; any other element is refused and named by its position.
- **`perceivo run --input-array` hands a component what the platform hands it.**
  Each element reaches the component as `type`, `data`, `mime_type` and `file_name`.
  It was the raw `{type, content}` you passed, so a component reading `el["data"]`
  failed locally and one reading `el["content"]` failed on the platform. Read `data`.
- **The local mock trace records a request's method and host only.** The line
  `perceivo run` prints and `--json` carries no longer hold the URL, which could
  hold a key in its query, userinfo or path.
- **Validator ids and the platform's rules.** `os.system`, `subprocess.run` and
  `subprocess.Popen` are reported as `SEC-CALL` (was `SEC-PROCESS`); `import redis`
  as a `SEC-IMPORT` warning (was `SEC-REDIS`), and `from redis import ...` warns
  too; a URL finding (`SEC-URL`) is info (was a warning). `marshal` and `shelve` are
  newly refused. What 1.0.0 refused beyond the platform's rules stays refused:
  `SEC-PROCESS` for the other `subprocess`, `os` and `socket` calls, `SEC-IMPORT` for
  `importlib.util` and `importlib.machinery`, `SEC-CALL` for `factory().eval()`.
  `VAL-IMPORT` still reports a `perceivo` name the installed SDK cannot resolve.
- **`perceivo validate component` and port counts, in the platform's words.** A count
  it refuses is `VAL-PORT-RULES` (was `PORT-RULE`). A manifest with no ports is a
  `VAL-PORTS` warning and is also refused by the count, and recorded ports with no manifest
  are counted, because creating either on the platform is refused. Those two refusals keep
  the `PORT-RULE` id 1.0.0 gave them, and their words are now the platform's budget (`AGENT
  requires 1 'in' ports; found 0.`). A port on a SCORING or EVALUATOR and a REVIEW port of
  direction OUT also stay `PORT-RULE` refusals. `perceivo validate orchestration` still
  counts a bundle's ports.
- **Two port budgets are the platform's, and tighter than 1.0.0.** A POLICY allows 0-1 tool
  ports (was 0-10), and an AGENT's declared out port is refused (`perceivo validate
  component` passed it). Chain an AGENT with `add_edge(agent, next)` or Pass-through mode.
- **`NodeShell.component_config` follows `config`.** It is a new field in that
  position, so later fields passed by position move by one; pass them by keyword.
- **`Edge.kind` has no default.** `Edge(source_port_id,
  target_port_id)` now carries `kind=None` (was `"MAINFLOW"`); pass the kind.
  The validator reports an edge with no kind as `ORCH-EDGE-KIND`
  (`VAL-EDGE-KIND-001`, an error) and never infers one; the bundle writer and
  the local runner refuse it. A project file written before kinds were stated
  (no `kind` key on an edge) still loads that edge as `MAINFLOW`, and `save()`
  writes `kind: MAINFLOW` for it; a `kind: null` is kept and refused.
- **The bundle writer no longer turns a MAINFLOW edge from an AGENT/FSM's
  declared out port into `config.mainflow_target_node_ref`.** The edge is kept,
  and the platform and validator refuse it (`VAL-MAINFLOW-OUT-001`). Use
  `add_edge(agent, next)`, which hops through the phantom port, or set the
  config key. So the writer also stops retiring that out port and folding its response
  contract into the IN port (`_bundle/_mainflow_ports.py` in 1.0.0): the port is refused
  instead. Declare the response contract on the IN port.
- **`AgentOutput.conversation_log` is required.** It is now a
  keyword-only argument with no default; an empty string `""` is a valid
  log. Every AGENT return must pass it: `AgentOutput(artifact=...)` raises
  `TypeError`, and in `AgentOutput(a, {}, log)` the third value binds to
  `artifacts` and the call raises `TypeError` for the missing keyword. The
  validator's new `VAL-AGENT-LOG` is an error and checks every reachable return, following
  local helpers, with the same id and severity as the platform. `perceivo run`
  fails an AGENT node whose result has no `conversation_log` with the
  `VAL-AGENT-LOG` message. Scaffolds, templates and examples pass it on every
  return. The vendored platform validator is re-synced.
- **Library templates re-synced with the platform library.** The
  conditional router, iterator, parallel executor and sequential executor
  orchestrations ship a slot placeholder wired into every slot, so a used
  copy runs end to end as it is. Each placeholder forwards what it received
  and adds `slot` and `slot_placeholder`; replace it with the real work. The
  sequential executor raises `UnwiredStateError` naming the state when a
  state in its States list has no connection; it used to stop silently. The
  Error Handler's primary placeholder fails on purpose to show the retry and
  fallback path, and the primary runs `1 + max_retries` times before the
  policy is consulted. Component templates raise typed SDK errors
  (`ServiceError` for a failed upstream call, `NotFoundError` for a missing
  file) where they raised `RuntimeError`.
- **The validator's connection matrix matches the platform.** An AGENT calls only a
  TOOL or a REVIEW: an AGENT to ADAPTER connection by INVOKE stays `ORCH-CONN-001`, because
  an ADAPTER is a chain step and is never called. Carrying the mainflow out of an AGENT is
  still `ORCH-MFOUT`.
- **Request signer error messages.** The bundled request signer is updated to
  the current reference signer. The errors for a missing audience, a
  repeated `Content-Type` or `Perceivo-Organization` header, and a malformed
  `Perceivo-Organization` value are reworded. Signatures are unchanged.

### Fixed

- **Data can no longer choose the file a local model bundle unpickles.** A graph
  node refuses `model_path` in its input and takes it only from the node's
  `config`; a direct single-component run still takes it from the input. A UNC
  path or URL is refused, a manifest `filename` must stay inside the bundle
  directory, and an unknown `artifact_type` is refused rather than unpickled.
- **`perceivo.capabilities.list`, `graphs` and `graph` work in a local run again.**
  They raised `AttributeError` on `LocalExtensionManager`. The published 1.0.0
  served them from `mocks.seed.capabilities`, so this restores what 1.0.0
  shipped: the service is `mock` or `disabled`, and with nothing seeded the
  organization has no capabilities.

- **No edge is silently dropped.** The local runner and the
  inline-nested flatten pass raise `ConfigurationError` (`ORCH-EDGE-KIND`) on
  an edge whose kind is null, empty or not MAINFLOW/INVOKE, instead of
  skipping it and running a smaller graph. The bundle writer raises on an edge
  whose port it does not export, and on a non-MAINFLOW edge from a phantom
  (virtual) port, instead of dropping it from the bundle.
- **A stacked AGENT edge no longer depends on call order.**
  `add_edge(agent, sub, source_port="tools", kind="INVOKE")` and the agent's
  mainflow hop build the same graph and bundle in either order. The bundle writer
  raises on an INVOKE from a phantom port.
- **The HTTP exception handler keeps response headers.** The
  `HTTPException` handler installed by `register_exception_handlers` now sends
  the headers the exception was raised with, such as `WWW-Authenticate` on a
  401 and `Retry-After` on a 429. It used to drop them. The JSON error body is
  unchanged.
- **`billing_usage` is documented as not supplied.** The docstrings of
  `EvaluatorComponent.online_evaluation`, the `perceivo.capability` module and
  `OnlineEvaluationInput` said the platform passes the organization's
  orchestration usage in `billing_usage`. It does not: the argument is always
  `None`; none of the four statistics is currently supplied. Documentation
  only; no behaviour changes.
- **`perceivo run --resume` starts the run as it first started.** The checkpoint keeps the
  input artifact and the resumed run gets it back; it had none. The checkpoint is marked
  resumed only when the run completes, so a resume that fails can be tried again.

### Internal names 1.0.0 had that this release replaced

- `orchestration._builder._bundle_project._first_set` is
  `_bundle_mainflow._first_set_item`, which also returns the key, so an index target is
  read as a position.
- `reviews._answers._matrix_axes` is `matrix_axes`, unchanged, because
  `runner._review_responders` reads it too.
- `runner.executor._run_setup_hook` is `runner._component_execution.run_setup_hook`, moved.
- `_manifest_yaml_packages` is
  `_bundle_integrity._manifest_packages`.

## [1.0.0] - 2026-10-13

The first stable release of `perceivo`, the Python SDK for writing components
that run on the Perceivo platform. Requires Python 3.11 or later.

### Added

- **Authoring decorators.** Eight component types, each with a decorator and a
  base class: `@agent`, `@tool`, `@fsm`, `@policy`, `@adapter`, `@review`,
  `@start` and `@end`, with a typed input and output pair for each in
  `perceivo.primitives`.
- **Machine learning and capability extensions.** `FeatureComponent`,
  `TrainingComponent`, `InferenceComponent` and `EvaluationComponent` in
  `perceivo.intelligence`, and scoring and evaluator base classes in
  `perceivo.capability`.
- **Orchestration primitives.** Port-addressed calls between nodes with
  `perceivo.flow`, interactive streaming with `perceivo.stream`, and durable
  conversation logs for tracing an agent's reasoning across a run.
- **Configuration and secrets.** Declared parameters through `perceivo.params`,
  and secrets resolved by name at call time through `perceivo.secrets`, never
  placed in the process environment.
- **Files.** The organization's file store through `perceivo.files`, read-only
  system containers through `perceivo.files.platform`, and per-run scratch space
  through `perceivo.files.working`.
- **Managed and cluster services.** Model invocation (chat, embeddings, content
  safety and groundedness) and managed database queries through
  `perceivo.managed_service`, and connections to Milvus, Elasticsearch, Redis and
  MCP through `perceivo.cluster`. The other `AIService` members are reserved and
  raise `NotImplementedError`.
- **Intelligence and reviews.** Predictions and prediction history through
  `perceivo.intelligence.inference`, the feature store through
  `perceivo.intelligence.features`, and completed human-review results through
  `perceivo.reviews`.
- **Observability.** Structured logging and log queries with `perceivo.log`,
  cost attribution and model pricing with `perceivo.cost`, and subscription-based
  alerts and direct notifications with `perceivo.alerts`.
- **Validator.** Static validation of components and orchestrations with
  machine-readable reports, through `perceivo.validator`. `perceivo validate`
  fails a component that names an SDK attribute or module the installed SDK
  does not provide (`VAL-IMPORT`), reporting the error the run would raise at
  load.
- **Local runner.** Single-process local execution of components and
  orchestrations, with per-service mock or local backends, a mock trace, event
  streaming and run history, through `perceivo.runner`, `perceivo.local`,
  `perceivo.config` and `perceivo.bootstrap`.
- **CLI.** The `perceivo` command: `init`, `new`, `validate`, `run`, `mock`,
  `import-bundle`, `export` and `publish`.
- **Templates.** A catalog of component and orchestration templates through
  `perceivo.templates` and `perceivo new --template`.
- **Publishing.** `perceivo.orchestration.publish` and `perceivo publish`, with
  API key, HMAC-signed API key and Microsoft Entra ID authentication, and a
  dry-run mode that builds the bundle without uploading it.
- **Typed errors and pagination.** A single `PerceivoError` hierarchy with
  retryable service errors, and a `Page[T]` type for paginated results.

### Repository

- **Examples.** Three orchestration packages under `examples/orchestrations/`,
  each byte-identical to its published download, with its import file,
  component folders and a notebook that runs it locally.

[1.0.1]: https://github.com/ConceptBuilderAI/perceivo/releases/tag/v1.0.1
[1.0.0]: https://github.com/ConceptBuilderAI/perceivo/releases/tag/v1.0.0
