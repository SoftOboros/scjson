"""
Agent Name: generator-reproducibility

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Verify release generation against the maintained artifacts and schema rules.
"""
from importlib.metadata import version
import json
from pathlib import Path
import subprocess
import sys

from click.testing import CliRunner
import pytest

from scjson.cli import main
from scjson.pydantic import Scxml
from scjson.jinja_gen import JinjaGenPydantic


ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize("command,paths", [
    ("typescript", ["js/src/scjsonProps.ts"]),
    ("rust", ["rust/src/scjson_props.rs", "js/src/scjson_props.rs"]),
    ("ruby", ["ruby/lib/scjson/types.rb"]),
    ("schema", ["scjson.schema.json", "js/scjson.schema.json",
                "java/src/main/resources/scjson.schema.json"]),
])
def test_release_generation(command, paths, tmp_path):
    """Rebuild each artifact without giving the writer any previous output."""
    result = CliRunner().invoke(main, [command, "-o", str(tmp_path)], catch_exceptions=False)
    assert result.exit_code == 0, result.output
    generated = (tmp_path / Path(paths[0]).name).read_bytes()
    assert b"\r" not in generated
    if command == "schema":
        assert generated.endswith(b"\n")
        schema = json.loads(generated)
        # Preserve the installed Pydantic's Decimal constraints, including
        # the pattern emitted by newer versions for Scxml.version.
        model = Scxml.model_json_schema()["$defs"]["Scxml"]
        assert schema["properties"]["version"] == model["properties"]["version"]
        assert schema["$defs"]["Scxml"]["properties"]["version"] == model["properties"]["version"]
        for node in (schema, *schema["$defs"].values()):
            attrs = node.get("properties", {}).get("other_attributes", {})
            assert attrs.get("additionalProperties") is not True
        if version("pydantic") != "2.11.7":
            return  # Only the release toolchain owns the schema byte comparison.
    for path in paths:
        assert generated == (ROOT / path).read_bytes().replace(b"\r\n", b"\n"), path


@pytest.mark.parametrize("additional", [True, False, {"type": "string"}])
def test_attribute_map_preserves_restrictions(additional):
    """Only a redundant unrestricted schema may be omitted."""
    properties = {
        "other_attributes": {"type": "object", "additionalProperties": additional},
        "unrelated": {"type": "object", "additionalProperties": True},
    }
    schema = {"$defs": {"Send": {"properties": properties}}}
    actual = JinjaGenPydantic._patch_json_schema(schema)["$defs"]["Send"]["properties"]
    expected = {"type": "object"}
    if additional is not True:
        expected["additionalProperties"] = additional
    assert actual["other_attributes"] == expected
    assert actual["unrelated"] == {"type": "object", "additionalProperties": True}


@pytest.mark.parametrize("family", ["pydantic", "pydantic_strict"])
def test_version_regeneration(family, tmp_path):
    """Reproduce both models from legacy field output and verify idempotence."""
    expected = (ROOT / "py/scjson" / family / "generated.py").read_text(encoding="utf-8")
    marker = "    version: Decimal = field(\n"
    assert expected.count(marker) == 1
    target = tmp_path / "generated.py"
    target.write_text(expected.replace(marker, marker + "        const=True,\n"), encoding="utf-8")
    for _ in range(2):
        subprocess.run(
            [sys.executable, "-X", "utf8", str(ROOT / "py/patch_scxml_forward_ref.py"),
             "--file", str(target)],
            check=True,
        )
        assert target.read_bytes() == expected.encode("utf-8")
