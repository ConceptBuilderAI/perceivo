"""Import portable platform bundles as runnable local SDK projects."""

from __future__ import annotations

import json
from pathlib import Path

import click


@click.command("import-bundle")
@click.argument("bundle", type=click.Path(exists=True, dir_okay=False, path_type=Path))
@click.option(
    "--output",
    "output_dir",
    default=".",
    type=click.Path(file_okay=False, path_type=Path),
    help="Directory in which to create the local project / component.",
)
@click.option(
    "--name",
    "name_override",
    help="For a component, the file name to write, used exactly (no extension); "
    "for an orchestration, the project name.",
)
@click.option(
    "--members",
    type=click.Path(exists=True, file_okay=False, path_type=Path),
    help="Imported capability project whose members '@member:<name>' nodes nest.",
)
@click.option(
    "--config",
    "config_path",
    default=None,
    help="perceivo.yaml whose secrets source binds the bundle's secret aliases by name.",
)
def import_bundle(
    bundle: Path,
    output_dir: Path,
    name_override: str | None,
    members: Path | None,
    config_path: str | None,
) -> None:
    """Convert a platform BUNDLE (component, orchestration or capability) into local files."""
    from ..component import load_bundle as import_component
    from ..orchestration import load_bundle as import_orchestration

    try:
        data = json.loads(bundle.read_text(encoding="utf-8"))
        if data.get("export_type") == "component":
            out = import_component(data, str(output_dir), name_override=name_override)
        else:
            out = import_orchestration(
                data, str(output_dir), name_override=name_override, members=members
            )
    except (OSError, ValueError) as exc:
        raise click.ClickException(str(exc)) from exc
    _warn_about_declared_packages(data)
    if data.get("export_type") != "component":
        _bind_secrets(Path(out), config_path)
    click.echo(str(out))


def _bind_secrets(project: Path, config_path: str | None) -> None:
    """Bind secret aliases to the local config's secrets by name; warn about the rest.

    The platform seed walker binds each alias to the org secret of that name and
    the import route reports the rest as ``unresolved_secrets``. Here the local
    secrets source plays the org's part. Only names are written, never values.
    """
    from .. import config as _config
    from .._bundle._local_secrets import bind_project_secrets, local_secret_checker

    if not (project / "orchestration.yaml").is_file():
        return
    unresolved = bind_project_secrets(
        project, local_secret_checker(_config.load(config_path)), write=True
    )
    warn_unresolved_secrets(unresolved)


def warn_unresolved_secrets(unresolved: list[dict]) -> None:
    """Print one WARNING line naming the aliases no local secret binds (names only)."""
    if not unresolved:
        return
    names = ", ".join(
        f"{u['alias']} (node {u.get('node_ref')}"
        + (f" in {u['orchestration_ref']}" if u.get("orchestration_ref") else "")
        + (", required" if u.get("required") else ", optional")
        + ")"
        for u in unresolved
    )
    click.echo(
        f"WARNING: unresolved secrets, no value in the local secrets source: {names}",
        err=True,
    )


def _warn_about_declared_packages(data: dict) -> None:
    """Warn about ``additional_packages`` this environment cannot satisfy.

    Component bundles carry the list on the single component; orchestration
    bundles carry it on the metadata and on every component definition, nested
    ones included.
    """
    from .._internal.packages import missing_packages, missing_packages_warning
    from ..orchestration._builder._bundle_integrity import collect_additional_packages

    if data.get("export_type") == "component":
        declared = (data.get("component") or {}).get("additional_packages") or []
    elif data.get("export_type") == "capability_bundle":
        declared = sorted(
            {
                package
                for member in data.get("members") or []
                if isinstance(member, dict)
                for package in collect_additional_packages(member)
            }
        )
    else:
        declared = collect_additional_packages(data)
    missing = missing_packages(declared)
    if missing:
        click.echo(
            "WARNING: " + missing_packages_warning(missing, where="This bundle"),
            err=True,
        )
