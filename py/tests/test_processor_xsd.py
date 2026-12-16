"""
Agent Name: processor-validation

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Check authored processor choice independently of the canonical model defaults.
"""
import importlib.util
from pathlib import Path

import pytest
import xmlschema

from scjson import dataclasses, dataclasses_strict, pydantic, pydantic_strict

ROOT = Path(__file__).resolve().parents[2]
EXTERNAL = ROOT / "xsd" / "scxml-external-strict.xsd"


@pytest.fixture(scope="module")
def validator():
    """Use the installed XSD 1.1 implementation and local schema files only."""
    return xmlschema.XMLSchema11(ROOT / "xsd" / "scxml-strict.xsd", allow="local")


@pytest.mark.parametrize("defaults", [True, False])
@pytest.mark.parametrize("tag", ["send", "invoke"])
@pytest.mark.parametrize("attrs,accepted", [
    ("", True), ('type="scxml"', True), ('type="x-host"', True),
    ('typeexpr="processor"', True),
    ('type="scxml" typeexpr="processor"', False),
    ('type="x-host" typeexpr="processor"', False),
])
def test_authored_processor_choice(validator, defaults, tag, attrs, accepted):
    """Only an authored pair should trigger the processor assertion."""
    body = (f'<onentry><send event="go" {attrs}/></onentry>' if tag == "send"
            else f'<invoke src="child.scxml" {attrs}/>')
    xml = ('<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0" initial="s">'
           f'<state id="s">{body}</state></scxml>')
    errors = list(validator.iter_errors(xml, use_defaults=defaults))
    if accepted:
        assert not errors
    else:
        assert len(errors) == 1
        assert errors[0].validator.elem.get("test").strip() == "not(@type and @typeexpr)"


@pytest.mark.parametrize("models", [dataclasses, dataclasses_strict, pydantic, pydantic_strict])
@pytest.mark.parametrize("name", ["Send", "Invoke"])
def test_canonical_processor_alias(models, name):
    """All generated readers retain the stored default with or without an expression."""
    cls = getattr(models, name)
    assert cls().type_value == "scxml"
    assert cls(typeexpr="processor").type_value == "scxml"


def test_strict_schema_patch_is_reversible_and_scoped(tmp_path):
    """Regeneration may change only the two processor defaults in the strict schema."""
    spec = importlib.util.spec_from_file_location("processor_patch", ROOT / "py" / "patch_processor_types.py")
    patch = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(patch)
    path = tmp_path / EXTERNAL.name
    checked = EXTERNAL.read_bytes()
    original = checked.replace(patch.VALIDATION, patch.MODEL)
    assert original.count(patch.MODEL) == 2
    path.write_bytes(original)
    patch.configure(path, for_models=False)
    assert path.read_bytes() == checked
    patch.configure(path, for_models=False)
    assert path.read_bytes() == checked
    patch.configure(path, for_models=True)
    assert path.read_bytes() == original
    for bad in [checked.replace(patch.VALIDATION, patch.MODEL, 1),
                checked.replace(b'scxml.invoke.attlist', b'scxml.other.attlist'),
                original.replace(patch.MODEL, b"", 1)]:
        path.write_bytes(bad)
        with pytest.raises(ValueError):
            patch.configure(path, for_models=False)
        assert path.read_bytes() == bad
