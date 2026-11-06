"""The input-artifact options of ``perceivo run component`` and ``perceivo run orchestration``.

``--input`` and ``--input-file`` carry request data; these carry the run's input
artifact, one per run: text, JSON, a file or an array. With none given, the artifact is none.
"""

import json
import mimetypes
from pathlib import Path

import click

from ..types.artifact import Artifact, ArtifactType

_UTF8 = "utf-8"
#: An array element is one of these, as the platform requires.
_ARRAY_ELEMENT_MIME = {
    "text": "text/plain",
    "json": "application/json",
    "file": "application/octet-stream",
}
#: Longest slice of a rejected element type echoed back (as the platform's).
_ELEMENT_ECHO_LIMIT = 40

# Flag spelling -> the parameter click passes it under.
_FLAGS = {
    "--input-text": "input_text",
    "--input-text-file": "input_text_file",
    "--input-json": "input_json_artifact",
    "--input-json-file": "input_json_artifact_file",
    "--input-artifact-file": "input_artifact_file",
    "--input-array": "input_array",
}


def artifact_options(func):
    """The input-artifact options every run command takes."""
    for option in reversed(
        [
            click.option("--input-text", "input_text", default=None, help="Input artifact: text."),
            click.option(
                "--input-text-file",
                "input_text_file",
                default=None,
                help="Input artifact: text, read from a UTF-8 file.",
            ),
            click.option(
                "--input-json",
                "input_json_artifact",
                default=None,
                help="Input artifact: JSON, as a JSON string.",
            ),
            click.option(
                "--input-json-file",
                "input_json_artifact_file",
                default=None,
                help="Input artifact: JSON, read from a file.",
            ),
            click.option(
                "--input-artifact-file",
                "input_artifact_file",
                default=None,
                help="Input artifact: a file, passed as its bytes.",
            ),
            click.option(
                "--input-mime",
                "input_mime",
                default=None,
                help="MIME type of the input artifact (default: by type, or the file's extension).",
            ),
            click.option(
                "--input-array",
                "input_array",
                default=None,
                help=(
                    'Input artifact: an array, a JSON array of {"type", "content"} items '
                    "(text, json or file). The component receives each as type, data, "
                    "mime_type and file_name, as on the platform."
                ),
            ),
        ]
    ):
        func = option(func)
    return func


def build_input_artifact(
    input_text=None,
    input_text_file=None,
    input_json_artifact=None,
    input_json_artifact_file=None,
    input_artifact_file=None,
    input_mime=None,
    input_array=None,
):
    """The ``Artifact`` the options name, or ``None`` when they name none."""
    given = {
        flag: value
        for flag, value in zip(
            _FLAGS,
            (
                input_text,
                input_text_file,
                input_json_artifact,
                input_json_artifact_file,
                input_artifact_file,
                input_array,
            ),
            strict=True,
        )
        if value is not None
    }
    if len(given) > 1:
        raise click.UsageError(f"Give one input artifact, not {len(given)}: {', '.join(given)}.")
    if not given:
        if input_mime is not None:
            raise click.UsageError("--input-mime needs an input artifact option.")
        return None
    flag, value = next(iter(given.items()))
    if flag == "--input-text":
        return Artifact(ArtifactType.TEXT, value, mime_type=input_mime or "text/plain")
    if flag == "--input-text-file":
        return Artifact(
            ArtifactType.TEXT, _read_text(flag, value), mime_type=input_mime or "text/plain"
        )
    if flag in ("--input-json", "--input-json-file"):
        text = value if flag == "--input-json" else _read_text(flag, value)
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise click.BadParameter(f"not JSON: {exc}", param_hint=flag) from None
        return Artifact(ArtifactType.JSON, data, mime_type=input_mime or "application/json")
    if flag == "--input-array":
        try:
            data = json.loads(value)
        except ValueError as exc:
            raise click.BadParameter(f"not JSON: {exc}", param_hint=flag) from None
        if not isinstance(data, list):
            raise click.BadParameter("not a JSON array: give [...]", param_hint=flag)
        elements = [_array_element(flag, index, element) for index, element in enumerate(data)]
        return Artifact(ArtifactType.ARRAY, elements, mime_type=input_mime or "application/json")
    path = Path(value)
    mime = input_mime or mimetypes.guess_type(path.name)[0] or "application/octet-stream"
    return Artifact(ArtifactType.FILE, _read(flag, value), mime_type=mime, file_name=path.name)


def _array_element(flag: str, index: int, element) -> dict:
    """The element as the platform hands it to a component; never echo content.

    Refuses what the platform refuses. The component reads ``type``, ``data``,
    ``mime_type`` and ``file_name``: ``data`` is the element's ``data``, else its
    ``content`` (a string of JSON decoded for a ``json`` element), and the MIME
    type follows from the element type.
    """
    if not isinstance(element, dict):
        raise click.BadParameter(f"array element {index} must be an object", param_hint=flag)
    raw = element.get("type")
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise click.BadParameter(f"array element {index}: missing artifact type", param_hint=flag)
    kind = raw.strip().lower() if isinstance(raw, str) else None
    if kind not in _ARRAY_ELEMENT_MIME:
        shown = repr(raw[:_ELEMENT_ECHO_LIMIT]) if isinstance(raw, str) else type(raw).__name__
        raise click.BadParameter(
            f"array element {index}: unknown artifact type {shown}: expected text, json or file",
            param_hint=flag,
        )
    data = element.get("data")
    if data is None:
        data = element.get("content")
        if kind == "json" and isinstance(data, str):
            try:
                data = json.loads(data)
            except (ValueError, RecursionError):
                raise click.BadParameter(
                    f"array element {index}: invalid json", param_hint=flag
                ) from None
    return {
        "type": kind,
        "data": data,
        "mime_type": _ARRAY_ELEMENT_MIME[kind],
        "file_name": element.get("file_name"),
    }


def _read(flag: str, value: str) -> bytes:
    try:
        return Path(value).read_bytes()
    except OSError as exc:
        raise click.BadParameter(
            f"cannot read {value}: {exc.strerror or exc}", param_hint=flag
        ) from None


def _read_text(flag: str, value: str) -> str:
    try:
        return _read(flag, value).decode(_UTF8)
    except UnicodeDecodeError:
        raise click.BadParameter(f"{value} is not UTF-8 text", param_hint=flag) from None
