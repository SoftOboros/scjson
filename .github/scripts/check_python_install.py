"""
Agent Name: ci-check-python-install

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Check an installed scjson Python package the way a user would meet it.  Used by
the python-fresh-install CI job and by the PyPI publish workflow before upload.

Run it with the Python whose environment holds the installed package (with the
pptx extra and pytest)::

    python .github/scripts/check_python_install.py --workdir <new folder>

It stops at the first failure, with a non-zero exit:

1. imports scjson, the CLI and both Pydantic model families in a fresh
   interpreter started in the work folder, and fails unless scjson comes from
   that environment's site-packages (never the checkout);
2. copies the adapter test and the three PowerPoint test files, with
   pytest.ini, out of the checkout into the work folder (test_pptx_optional.py
   puts its parent's parent on PYTHONPATH, which inside the checkout is the
   source) and runs them there; any skipped test is a failure, so a missing
   python-pptx cannot pass as skips;
3. converts one chart to SCJSON and back with the installed scjson command.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TESTS = (
    "test_adapter_compatibility.py",
    "test_pptx_layout.py",
    "test_pptx_package.py",
    "test_pptx_optional.py",
)
CHART = (
    '<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="Ready">'
    '<state id="Ready"><transition event="go" target="Done"/></state><final id="Done"/></scxml>'
)
IMPORT_CHECK = """
import pathlib, sysconfig
import scjson, scjson.cli
from scjson.pydantic import Scxml
from scjson.pydantic_strict import Scxml as StrictScxml
site = pathlib.Path(sysconfig.get_paths()['purelib']).resolve()
where = pathlib.Path(scjson.__file__).resolve()
print('scjson', where)
if site not in where.parents:
    raise SystemExit(f'scjson was imported from {where}, not from {site}')
print(Scxml().version, StrictScxml().version)
"""


def run(args: list[str], cwd: Path) -> None:
    """Run a command in ``cwd``; stop with its exit code if it fails."""
    print("+", " ".join(args), flush=True)
    result = subprocess.run(args, cwd=str(cwd))
    if result.returncode:
        sys.exit(result.returncode)


def check_import(workdir: Path) -> None:
    """Step 1: import from the installed copy."""
    print("== Import the installed scjson", flush=True)
    run([sys.executable, "-c", IMPORT_CHECK], workdir)


def check_tests(workdir: Path) -> None:
    """Step 2: the adapter and PowerPoint tests, with no skip allowed."""
    print("== Adapter and PowerPoint tests against the installed copy", flush=True)
    dest = workdir / "tests"
    dest.mkdir()
    shutil.copy2(REPO / "pytest.ini", workdir / "pytest.ini")
    for name in TESTS:
        shutil.copy2(REPO / "py" / "tests" / name, dest / name)
    run([sys.executable, "-m", "pytest", "-q", "-rs", "-p", "no:cacheprovider", "--junitxml=junit.xml", "tests"],
        workdir)
    cases = list(ET.parse(workdir / "junit.xml").getroot().iter("testcase"))
    skipped = [c.get("classname") + "::" + c.get("name") for c in cases if c.find("skipped") is not None]
    print(len(cases), "tests,", len(skipped), "skipped")
    if not cases or skipped:
        sys.exit("Skipped tests are failures in this job: " + ", ".join(skipped))


def check_conversion(workdir: Path) -> None:
    """Step 3: one chart through the installed scjson command, both ways."""
    print("== Convert a chart with the installed scjson command", flush=True)
    command = shutil.which("scjson", path=str(Path(sys.executable).parent))
    if command is None:
        sys.exit(f"No scjson command next to {sys.executable}")
    (workdir / "fresh-chart.scxml").write_text(CHART, encoding="utf-8")
    run([command, "json", "fresh-chart.scxml", "-o", "fresh-chart.scjson"], workdir)
    run([command, "xml", "fresh-chart.scjson", "-o", "fresh-chart.back.scxml"], workdir)
    forward = (workdir / "fresh-chart.scjson").read_text(encoding="utf-8")
    back = (workdir / "fresh-chart.back.scxml").read_text(encoding="utf-8")
    print(forward)
    print(back)
    if '"Done"' not in forward or 'id="Done"' not in back:
        sys.exit("The converted chart lost its final state")


def main() -> None:
    """Run the three checks in order."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--workdir", type=Path, required=True, help="A new folder outside the checkout.")
    workdir = parser.parse_args().workdir.resolve()
    if workdir == REPO or REPO in workdir.parents:
        sys.exit(f"The work folder must be outside the checkout: {workdir}")
    workdir.mkdir(parents=True, exist_ok=False)
    check_import(workdir)
    check_tests(workdir)
    check_conversion(workdir)
    print("Installed scjson checks passed.")


if __name__ == "__main__":
    main()
