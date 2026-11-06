"""perceivo run: run components and orchestrations locally against mocks."""

import asyncio
import json

import click

# The report lives in its own module; these names stay importable from here.
from ._run_artifact import artifact_options, build_input_artifact
from ._run_output import RESULT_NODE, _emit, _print_human, _result_dict  # noqa: F401

_UTF8 = "utf-8"


# Exit code of a run parked pending_review: not a failure, and not done.
EXIT_PENDING_REVIEW = 3


def _review_options(func):
    """The four review options every run command takes."""
    for option in reversed(
        [
            click.option(
                "--review-answers",
                "review_answers",
                default=None,
                help="JSON file of REVIEW answers, keyed by node id.",
            ),
            click.option(
                "--interactive-review",
                "interactive_review",
                is_flag=True,
                help="Answer each REVIEW at the terminal.",
            ),
            click.option(
                "--review-mode",
                "review_mode",
                default=None,
                help="Run-level REVIEW mode: continue, pause or stop.",
            ),
            click.option(
                "--pause-timeout",
                "pause_timeout",
                type=int,
                default=None,
                help="Minutes a pause REVIEW waits before it converts to stop.",
            ),
        ]
    ):
        func = option(func)
    return func


def _build_review_options(review_answers, interactive_review, review_mode, pause_timeout):
    """Validate the review options and build the runner's ``ReviewOptions``."""
    from ..runner._review import ReviewAnswerError, ReviewOptions, load_answers_file

    answers = None
    if review_answers:
        try:
            answers = load_answers_file(review_answers)
        except (OSError, ValueError, ReviewAnswerError) as exc:
            raise click.ClickException(f"--review-answers: {exc}") from None
    opts = ReviewOptions(
        answers=answers,
        answers_path=review_answers,
        interactive=interactive_review,
        review_mode=review_mode,
        pause_timeout_minutes=pause_timeout,
    )
    problems = opts.problems()
    if problems:
        raise click.ClickException("; ".join(problems))
    return opts


def _exit_for(result) -> None:
    """Exit 3 for a parked run, 1 for a failed one, 0 otherwise."""
    if getattr(result, "status", None) == "pending_review":
        raise SystemExit(EXIT_PENDING_REVIEW)
    if not result.success:
        raise SystemExit(1)


@click.group(invoke_without_command=True)
@click.option(
    "--resume",
    "resume_run_id",
    default=None,
    help="Resume a run parked pending_review, by its run id.",
)
@click.option(
    "--config", "resume_config", default=None, help="Path to perceivo.yaml (with --resume)."
)
@click.option("--json", "resume_json", is_flag=True, help="Emit a JSON result (with --resume).")
@_review_options
@click.pass_context
def run(
    ctx,
    resume_run_id,
    resume_config,
    resume_json,
    review_answers,
    interactive_review,
    review_mode,
    pause_timeout,
):
    """Run components and orchestrations locally."""
    if ctx.invoked_subcommand is not None:
        return
    if not resume_run_id:
        click.echo(ctx.get_help())
        return
    from ..runner._review_run import ReviewCheckpointError
    from ..runner.executor import resume_run as _resume_run

    opts = _build_review_options(review_answers, interactive_review, review_mode, pause_timeout)
    try:
        result = asyncio.run(
            _resume_run(resume_run_id, review_options=opts, config_path=resume_config)
        )
    except ReviewCheckpointError as exc:
        raise click.ClickException(str(exc)) from None
    _emit(result, resume_json)
    _exit_for(result)


@run.command()
@click.argument("script_path")
@click.option(
    "--type",
    "component_type",
    default=None,
    help="Component type (read from the manifest, else inferred from the script).",
)
@click.option("--manifest", "manifest_path", default=None, help="Path to manifest YAML.")
@click.option("--input", "input_json", default=None, help="Input data as JSON string.")
@click.option("--input-file", default=None, help="Path to JSON file with input data.")
@click.option("--config", "config_path", default=None, help="Path to perceivo.yaml.")
@click.option("--json", "as_json", is_flag=True, help="Emit a machine-readable JSON result.")
@artifact_options
@_review_options
def component(
    script_path: str,
    component_type: str | None,
    manifest_path: str | None,
    input_json: str | None,
    input_file: str | None,
    config_path: str | None,
    as_json: bool,
    review_answers: str | None,
    interactive_review: bool,
    review_mode: str | None,
    pause_timeout: int | None,
    **artifact_opts,
):
    """Run a single component (a REVIEW may be given as its manifest YAML)."""
    from pathlib import Path

    from ..runner import run_component as _run_component

    input_data = {}
    if input_json:
        input_data = json.loads(input_json)
    elif input_file:
        input_data = json.loads(Path(input_file).read_text(encoding=_UTF8))
    input_artifact = build_input_artifact(**artifact_opts)

    opts = _build_review_options(review_answers, interactive_review, review_mode, pause_timeout)

    if Path(script_path).suffix.lower() in (".yaml", ".yml"):
        # A manifest-only component: today only a REVIEW, which has no script.
        manifest_path = manifest_path or script_path
        component_type = component_type or _manifest_type(script_path)
        if (component_type or "").upper() != "REVIEW":
            raise click.ClickException(
                f"{script_path} is a manifest; only a REVIEW runs without a script."
            )
    if not manifest_path:
        p = Path(script_path)
        candidate = p.with_suffix(".yaml")
        if candidate.exists():
            manifest_path = str(candidate)

    from ..validator._component_type import ComponentTypeError, resolve_component_type
    from ..validator._paths import read_text_or_reason

    # A script export refuses is refused here in its words, not run or crashed on;
    # a missing one is left to the runner's own report.
    if Path(script_path).exists():
        _, unreadable = read_text_or_reason(Path(script_path), script_path)
        if unreadable is not None:
            raise click.ClickException(unreadable)

    manifest_yaml = None
    if manifest_path:
        manifest_yaml, unreadable = read_text_or_reason(Path(manifest_path), manifest_path)
        if unreadable is not None:
            raise click.ClickException(unreadable)
    if (component_type or "").upper() != "REVIEW" or not manifest_yaml:
        try:
            component_type = resolve_component_type(script_path, component_type, manifest_yaml)
        except ComponentTypeError as exc:
            raise click.ClickException(str(exc)) from exc
    # Either the resolver returned a type, or the given one upper-cases to REVIEW.
    assert component_type is not None

    result = asyncio.run(
        _run_component(
            script_path=script_path,
            component_type=component_type,
            input_data=input_data,
            input_artifact=input_artifact,
            manifest_path=manifest_path,
            config_path=config_path,
            review_options=opts,
        )
    )

    _emit(result, as_json)
    _exit_for(result)


def _manifest_type(manifest_path: str) -> str | None:
    """The component type a manifest declares (``extension_type``, else ``category``)."""
    import yaml

    try:
        with open(manifest_path, encoding=_UTF8) as handle:
            data = yaml.safe_load(handle)
    except (OSError, yaml.YAMLError):
        return None
    if not isinstance(data, dict):
        return None
    for key in ("extension_type", "category", "type"):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip().upper()
    return None


@run.command()
@click.argument("project_dir", default=".")
@click.option("--input", "input_json", default=None, help="Input data as JSON string.")
@click.option("--input-file", default=None, help="Path to JSON file with input data.")
@click.option("--config", "config_path", default=None, help="Path to perceivo.yaml.")
@click.option("--mocks", "mocks_file", default=None, help="Path to a perceivo.mock.yaml seed file.")
@click.option("--json", "as_json", is_flag=True, help="Emit a machine-readable JSON result.")
@artifact_options
@_review_options
def orchestration(
    project_dir: str,
    input_json: str | None,
    input_file: str | None,
    config_path: str | None,
    mocks_file: str | None,
    as_json: bool,
    review_answers: str | None,
    interactive_review: bool,
    review_mode: str | None,
    pause_timeout: int | None,
    **artifact_opts,
):
    """Run an orchestration from a project directory."""
    import os
    from pathlib import Path

    from ..runner import run_orchestration as _run_orchestration
    from ..runner._nested import UnreadableChildError
    from ..validator._orchestration._loader import orchestration_unreadable
    from ..validator._orchestration._nested import nested_cycle

    unreadable = orchestration_unreadable(project_dir)
    if unreadable is not None:
        raise click.ClickException(unreadable)
    # A project that nests itself would recurse until the interpreter gives up.
    cycle = nested_cycle(project_dir)
    if cycle is not None:
        raise click.ClickException(cycle)

    opts = _build_review_options(review_answers, interactive_review, review_mode, pause_timeout)

    if mocks_file:
        os.environ["PERCEIVO_MOCKS_SEED_FILE"] = mocks_file

    input_data = {}
    if input_json:
        input_data = json.loads(input_json)
    elif input_file:
        input_data = json.loads(Path(input_file).read_text(encoding=_UTF8))
    input_artifact = build_input_artifact(**artifact_opts)

    try:
        result = asyncio.run(
            _run_orchestration(
                project_dir=project_dir,
                input_data=input_data,
                input_artifact=input_artifact,
                config_path=config_path,
                review_options=opts,
            )
        )
    except UnreadableChildError as exc:
        raise click.ClickException(str(exc)) from None

    # Not an ExecutionResult field: the run output reads it with getattr.
    vars(result)["unresolved_secrets"] = _unresolved_secrets(project_dir, config_path)
    _emit(result, as_json)
    _exit_for(result)


def _unresolved_secrets(project_dir: str, config_path: str | None) -> list[dict]:
    """The project's secret aliases the local secrets source holds no value for (names only)."""
    from .. import config as _config
    from .._bundle._local_secrets import bind_project_secrets, local_secret_checker

    try:
        has_value = local_secret_checker(_config.load(config_path))
    except Exception:
        return []
    return bind_project_secrets(project_dir, has_value, write=False)
