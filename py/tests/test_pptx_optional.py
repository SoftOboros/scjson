"""
Agent Name: scjson-pptx-optional-tests

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

The PowerPoint interchange is an optional extra (``scjson[pptx]``).  Without
``python-pptx`` the package, its other commands and a plain conversion behave
as before, ``scjson pptx export`` names the missing extra, and ``scjson pptx
import`` (which reads the package with ``lxml``) still works.

Each check runs in a fresh interpreter with an import blocker for ``pptx``,
since the other PowerPoint tests load ``python-pptx`` into this process.
"""

import os
import subprocess
import sys
from pathlib import Path

import pytest

PY_DIR = Path(__file__).resolve().parents[1]

BLOCK = """
import importlib.abc
import sys


class _NoPptx(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path, target=None):
        if name == "pptx" or name.startswith("pptx."):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None


sys.meta_path.insert(0, _NoPptx())
"""

CLI = """
from scjson.cli import main
main(sys.argv[1:], prog_name="scjson")
"""

CHART_SCXML = ('<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="Ready">'
               '<state id="Ready"><transition event="go" target="Done"/></state><final id="Done"/></scxml>')
CHART_SCJSON = '{"state":[{"id":"Ready","transition":[{"event":"go","target":["Done"]}]}],"final":[{"id":"Done"}]}'


def run(code: str, *args: str, blocked: bool, cwd: Path) -> subprocess.CompletedProcess:
    """Run ``code`` in a fresh interpreter, with ``pptx`` unimportable when ``blocked``."""
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(p for p in (str(PY_DIR), env.get("PYTHONPATH")) if p)
    script = (BLOCK if blocked else "import sys\n") + code
    return subprocess.run([sys.executable, "-c", script, *args], cwd=str(cwd), env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace")


def test_scjson_imports_without_python_pptx(tmp_path):
    code = """
import scjson
import scjson.cli
try:
    import pptx
    print("pptx importable")
except ModuleNotFoundError:
    print("pptx blocked")
print("render loaded" if "scjson.pptx_render" in sys.modules else "render not loaded")
"""
    result = run(code, blocked=True, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert result.stdout.split("\n")[:2] == ["pptx blocked", "render not loaded"]


def test_help_lists_the_commands_without_python_pptx(tmp_path):
    result = run(CLI, "--help", blocked=True, cwd=tmp_path)
    assert result.returncode == 0, result.stderr
    assert "json" in result.stdout and "pptx" in result.stdout


def test_a_plain_conversion_is_unchanged_without_python_pptx(tmp_path):
    (tmp_path / "chart.scxml").write_text(CHART_SCXML, encoding="utf-8")
    without = run(CLI, "json", "chart.scxml", "-o", "without.scjson", blocked=True, cwd=tmp_path)
    with_ = run(CLI, "json", "chart.scxml", "-o", "with.scjson", blocked=False, cwd=tmp_path)
    assert without.returncode == 0, without.stderr
    assert with_.returncode == 0, with_.stderr
    assert (tmp_path / "without.scjson").read_bytes() == (tmp_path / "with.scjson").read_bytes()


def test_pptx_export_without_python_pptx_names_the_extra(tmp_path):
    (tmp_path / "chart.scjson").write_text(CHART_SCJSON, encoding="utf-8")
    result = run(CLI, "pptx", "export", "chart.scjson", "-o", "deck.pptx", blocked=True, cwd=tmp_path)
    assert result.returncode != 0
    assert "PowerPoint export requires the scjson[pptx] extra." in result.stderr
    assert "Traceback" not in result.stderr
    assert not (tmp_path / "deck.pptx").exists()


def test_pptx_import_needs_no_python_pptx(tmp_path):
    pytest.importorskip("pptx")
    (tmp_path / "chart.scjson").write_text(CHART_SCJSON, encoding="utf-8")
    made = run(CLI, "pptx", "export", "chart.scjson", "--view", "both", "-o", "deck.pptx", blocked=False, cwd=tmp_path)
    assert made.returncode == 0, made.stderr
    without = run(CLI, "pptx", "import", "deck.pptx", "-o", "without.scjson", blocked=True, cwd=tmp_path)
    with_ = run(CLI, "pptx", "import", "deck.pptx", "-o", "with.scjson", blocked=False, cwd=tmp_path)
    assert without.returncode == 0, without.stderr
    assert with_.returncode == 0, with_.stderr
    assert (tmp_path / "without.scjson").read_bytes() == (tmp_path / "with.scjson").read_bytes()
