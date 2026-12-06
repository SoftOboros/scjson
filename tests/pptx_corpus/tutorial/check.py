"""Run the normal scjson CLI on the pinned tutorial charts in all deck modes.

Agent Name: scjson-pptx-tutorial-corpus

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from argparse import ArgumentParser
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path

from click.testing import CliRunner
from pptx import Presentation

from scjson.cli import main
from scjson.pptx_package import inspect_package


VIEWS = {"tabular": ["TABULAR"], "bubble": ["BUBBLE"], "both": ["TABULAR", "BUBBLE"]}
TUTORIAL = Path(__file__).resolve().parents[3] / "tutorial" / "Examples"


def cli(*args):
    result = CliRunner().invoke(main, list(map(str, args)), catch_exceptions=False)
    if result.exit_code:
        raise ValueError(result.output)
    return result.stderr.splitlines()


def digest(data):
    return sha256(data).hexdigest()


def check_links(file, manifest):
    deck = Presentation(file)
    by_key = {shape.name: shape for slide in deck.slides for shape in slide.shapes
              if shape.name in manifest["objects"]}
    slide_ids = {slide.name: slide.slide_id for slide in deck.slides}
    for left, right in manifest["pairs"].values():
        for one, other in ((left, right), (right, left)):
            expected = slide_ids[manifest["objects"][other]["sheet"]]
            assert by_key[one].click_action.target_slide.slide_id == expected, (file, one, other)
    return len(deck.slides)


def check(output, native):
    corpus = sorted(TUTORIAL.rglob("*.scxml"))
    assert len(corpus) == 21
    run = []
    for source_file in corpus:
        relative = source_file.relative_to(TUTORIAL).with_suffix("")
        canonical_file = output / "canonical" / relative.parent / f"{relative.name}.scjson"
        canonical_file.parent.mkdir(parents=True, exist_ok=True)
        if not native:
            cli("json", source_file, "-o", canonical_file)
        canonical = canonical_file.read_bytes()
        for view, views in VIEWS.items():
            deck_dir = output / ("native" if native else "decks") / relative
            deck_dir.mkdir(parents=True, exist_ok=True)
            deck_file = deck_dir / f"{view}.pptx"
            imported_dir = output / ("native-imports" if native else "imports") / relative
            imported_dir.mkdir(parents=True, exist_ok=True)
            restored_file = imported_dir / f"{view}.scjson"
            review_file = imported_dir / f"{view}.json"
            row = {"source": source_file.relative_to(TUTORIAL).as_posix(), "source_sha256": digest(source_file.read_bytes()),
                   "view": view, "canonical_sha256": digest(canonical)}
            try:
                renderer_diagnostics = [] if native else cli("pptx", "export", canonical_file,
                                                             "--view", view, "-o", deck_file)
                cli("pptx", "import", deck_file, "-o", restored_file, "--review", review_file)
                report = json.loads(review_file.read_bytes())
                assert report["views"] == views, "Imported views differ from the mode exported."
                data = deck_file.read_bytes()
                match = inspect_package(data)
                manifest = match.baseline.manifest()
                assert match.chart_payloads == {"CHART": canonical}, "Embedded chart differs from its canonical input."
                assert set(match.destinations) == {key for pair in manifest["pairs"].values() for key in pair}, (
                    "The located links differ from the declared pairs.")
                roles = Counter(mark["role"] for mark in manifest["objects"].values())
                row.update(deck_sha256=digest(data), slides=check_links(deck_file, manifest),
                           states=roles["STATE"], tables=roles["TABLE"], routes=roles["ROUTE"],
                           closing_links=len(match.destinations), exact_scjson=restored_file.read_bytes() == canonical,
                           edits=len(report["changes"]), import_diagnostics=report["diagnostics"])
                if not native:
                    row["export_diagnostics"] = renderer_diagnostics
            except (ValueError, OSError, KeyError, AssertionError) as exc:
                row["error"] = str(exc)
            run.append(row)
            print(relative.as_posix(), view, row.get("error", f"{row.get('slides')} slides"), flush=True)
    receipt = output / ("native-results.json" if native else "results.json")
    receipt.write_text(json.dumps(run, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    failed = [row for row in run if not row.get("exact_scjson") or row.get("edits") or row.get("import_diagnostics")]
    print(f"{len(run)-len(failed)}/{len(run)} exact chart recoveries with a clean layout review.")
    return bool(failed)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--native", action="store_true")
    options = parser.parse_args()
    raise SystemExit(check(options.output.resolve(), options.native))
