"""
Agent Name: adapter-compatibility

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Exercise both model families and conversion from a source or wheel installation.
"""
from decimal import Decimal
from xml.etree import ElementTree

from click.testing import CliRunner
import pytest

from scjson.cli import main
from scjson.pydantic import Scxml
from scjson.pydantic_strict import Scxml as StrictScxml


@pytest.mark.parametrize("model", [Scxml, StrictScxml])
def test_decimal_version(model):
    """Keep the historical Decimal default and explicit version behavior."""
    assert model().version == Decimal("1.0")
    assert model(version="1.1").version == Decimal("1.1")
    version = model.model_json_schema()["$defs"]["Scxml"]["properties"]["version"]
    assert version["default"] == "1.0"
    assert "const" not in version


def test_adapter_round_trip(tmp_path):
    """Exercise both conversion commands with the installed adapter."""
    namespace = "http://www.w3.org/2005/07/scxml"
    source = tmp_path / "source.scxml"
    middle = tmp_path / "chart.scjson"
    output = tmp_path / "result.scxml"
    source.write_text(
        f'<scxml xmlns="{namespace}" version="1.0" initial="a">'
        '<state id="a"><transition event="go" target="b"/></state>'
        '<final id="b"/></scxml>',
        encoding="utf-8",
    )
    for command, src, dst in [("json", source, middle), ("xml", middle, output)]:
        result = CliRunner().invoke(
            main, [command, str(src), "-o", str(dst)], catch_exceptions=False
        )
        assert result.exit_code == 0, result.output
    root = ElementTree.parse(output).getroot()
    assert root.tag == f"{{{namespace}}}scxml"
    assert root.get("version") == "1.0"
    assert root.get("initial") == "a"
    transition = root.find(f"{{{namespace}}}state[@id='a']/{{{namespace}}}transition")
    assert transition is not None and transition.get("event") == "go"
    assert transition.get("target") == "b"
    assert root.find(f"{{{namespace}}}final[@id='b']") is not None
