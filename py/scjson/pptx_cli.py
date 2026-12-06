"""Expose the optional PPTX interchange without loading it for other formats.

Agent Name: scjson-pptx-cli

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from decimal import Decimal
import json
from pathlib import Path

import click


SOURCE = click.Path(exists=True, dir_okay=False, path_type=Path)
DESTINATION = click.Path(dir_okay=False, path_type=Path)


def _distinct(source_paths, destinations):
    seen = {path.resolve() for path in source_paths if path is not None}
    for path in destinations:
        if path is not None:
            resolved = path.resolve()
            if resolved in seen:
                raise click.ClickException("Input and output paths must be distinct.")
            seen.add(resolved)


def _write(path, data):
    with click.open_file(str(path), "wb", atomic=True) as output:
        output.write(data)


def _json(value):
    def convert(item):
        if isinstance(item, Decimal):
            return str(item)
        raise TypeError(type(item).__name__)
    return (json.dumps(value, ensure_ascii=False, indent=2, default=convert) + "\n").encode()


@click.group(help="Export and import portable PowerPoint state charts.")
def pptx():
    """Manage the optional PowerPoint interchange."""


@pptx.command(name="export")
@click.argument("source", type=SOURCE)
@click.option("--view", type=click.Choice(("tabular", "bubble", "both")), default="both", show_default=True)
@click.option("-o", "--output", type=DESTINATION, required=True)
@click.option("--baseline-out", type=DESTINATION, help="Write the matching baseline for review of copied fragments.")
def export_deck(source, view, output, baseline_out):
    """Render a canonical SCJSON file to an editable deck."""
    _distinct((source,), (output, baseline_out))
    try:
        from .pptx_render import export_pptx
    except ModuleNotFoundError as exc:
        if exc.name == "pptx":
            raise click.ClickException("PowerPoint export requires the scjson[pptx] extra.") from exc
        raise
    try:
        result = export_pptx(source.read_bytes(), view=view)
        _write(output, result.data)
        if baseline_out:
            _write(baseline_out, result.baseline.payload)
    except (ValueError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    for diagnostic in result.diagnostics:
        click.echo(diagnostic, err=True)


@pptx.command(name="import")
@click.argument("source", type=SOURCE)
@click.option("-o", "--output", type=DESTINATION, help="Write recovered SCJSON.")
@click.option("--review", type=DESTINATION, help="Write proposed changes, conflicts and diagnostics as JSON.")
@click.option("--accept", type=click.IntRange(min=1), multiple=True, help="Apply a numbered change from the review.")
@click.option("--accept-all", is_flag=True, help="Apply every eligible change.")
@click.option("--baseline", type=SOURCE, help="Exact baseline from the original export.")
@click.option("--select", multiple=True, help="Logical object ID to review in a copied fragment. Include its frame.")
@click.option("--current", type=SOURCE, help="Current SCJSON for comparison. Required for copied fragments.")
def import_deck(source, output, review, accept, accept_all, baseline, select, current):
    """Recover the chart and preview PowerPoint layout edits."""
    from .pptx_layout import review_layout
    from .pptx_package import Baseline, _json_object, inspect_package

    if not (output or review):
        raise click.UsageError("Choose --output or --review.")
    if (accept or accept_all) and not output:
        raise click.UsageError("Accepting edits requires --output.")
    if accept and accept_all:
        raise click.UsageError("Choose --accept or --accept-all.")
    _distinct((source, baseline, current), (output, review))
    try:
        data = source.read_bytes()
        match = Baseline(baseline.read_bytes()) if baseline else None
        selected = select or None
        inspected = inspect_package(data, baseline=match, selected_objects=selected)
        manifest = inspected.baseline.manifest()
        roots = manifest["roots"]
        if len(roots) != 1:
            raise click.ClickException("The CLI requires a single root chart.")
        root = roots[0]
        saved = {root: _json_object(current.read_bytes())} if current else None
        result = review_layout(data, baseline=match, selected_objects=selected, current=saved)
        if any(index > len(result.changes) for index in accept):
            raise click.ClickException("The selected change is absent from this review.")
        selected_fields = [change.field for change in result.changes] if accept_all else [
            result.changes[index-1].field for index in accept]
        if review:
            changes = [{"id": index, "field": vars(change.field), "before": change.before, "after": change.after}
                       for index, change in enumerate(result.changes, 1)]
            conflicts = [{"field": vars(item.field), "chart_value": item.chart_value, "deck_values": item.deck_values}
                         for item in result.conflicts]
            _write(review, _json({"views": manifest["views"], "scope": inspected.scope, "changes": changes,
                                  "conflicts": conflicts, "diagnostics": result.diagnostics}))
        if output:
            documents = result.apply(selected_fields)
            original = inspected.chart_payloads.get(root)
            _write(output, original if original and not (current or selected_fields) else _json(documents[root]))
    except (ValueError, OSError, KeyError) as exc:
        raise click.ClickException(str(exc)) from exc
    for diagnostic in result.diagnostics:
        click.echo(diagnostic, err=True)
    if result.changes and not (accept or accept_all or review):
        click.echo(f"{len(result.changes)} proposed layout edits. Use --review to inspect them.", err=True)
