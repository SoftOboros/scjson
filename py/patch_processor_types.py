"""
Agent Name: processor-validation

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Separate strict XSD validation from canonical processor defaults for xsdata.

See docs/processor-compatibility.md. The non-strict schema is unchanged.
"""
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

from lxml import etree

XSD = Path(__file__).resolve().parents[1] / "xsd"
EXTERNAL = "scxml-external-strict.xsd"
MODEL = b'<xsd:attribute name="type" type="xsd:string" default="scxml"/>'
VALIDATION = (b'<xsd:attribute name="type" type="xsd:string"/> '
              b'<!-- scjson: validate authored processor choice before defaulting -->')


def configure(path: Path, *, for_models: bool) -> None:
    """Toggle exactly two declarations, refusing mixed or unexpected schemas."""
    source = path.read_bytes()
    lines = source.splitlines(keepends=True)
    schema = etree.fromstring(source, parser=etree.XMLParser(resolve_entities=False))
    ns = {"xs": "http://www.w3.org/2001/XMLSchema"}
    indices = []
    for tag in ("send", "invoke"):
        query = f"xs:attributeGroup[@name='scxml.{tag}.attlist']/xs:attribute[@name='type']"
        attr, = schema.findall(query, ns)
        indices.append(attr.sourceline - 1)
    current = {lines[index].strip() for index in indices}
    if current not in ({MODEL}, {VALIDATION}):
        raise ValueError(f"Unexpected or mixed processor declarations in {path}")
    desired = MODEL if for_models else VALIDATION
    if desired not in current:
        original, = current
        for index in indices:
            lines[index] = lines[index].replace(original, desired)
        path.write_bytes(b"".join(lines))


def generate_strict() -> None:
    """Keep the model defaults in a temporary input tree for both strict families."""
    with TemporaryDirectory() as tmp:
        schemas = Path(tmp) / "xsd"
        shutil.copytree(XSD, schemas)
        configure(schemas / EXTERNAL, for_models=True)
        for family in ("pydantic", "dataclasses"):
            subprocess.run([
                "xsdata", "generate", "--output", family,
                "--package", f"scjson.{family}_strict.generated",
                "--structure-style", "single-package", "--unnest-classes",
                "--relative-imports", str(schemas / "scxml-strict.xsd"),
            ], check=True)


if __name__ == "__main__":
    if sys.argv[1:] == ["--xsd"]:
        configure(XSD / EXTERNAL, for_models=False)
    elif sys.argv[1:] == ["--generate-strict"]:
        generate_strict()
    else:
        sys.exit("usage: patch_processor_types.py --xsd | --generate-strict")
