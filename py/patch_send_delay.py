"""
Agent Name: conv-j-send-delay-generation

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.

Remove the W3C ``default="0s"`` from the ``send`` ``delay`` attribute (CONV-J-8).

CONV-J (``docs/concepts/SCJSON-CONV-00-CONCEPTS.md``) makes ``send.delay``
optional with no value default, so an absent ``delay`` stays distinguishable
from an authored ``delay="0s"``. xsdata turns an XSD attribute default into a
model field default, so ``py/gen_models.sh`` runs this step on the downloaded
W3C XSDs before model generation. It is a recorded deviation from the W3C
text (``docs/COMPATIBILITY.md``, "Recorded deviation from the W3C schema
text") and changes nothing but the ``delay`` attribute of ``send``.

Usage: ``python patch_send_delay.py --xsd``

The step is not atomic across the two files. ``main`` patches
``scxml-module-external.xsd`` first and ``scxml-external-strict.xsd`` second,
each with its own write. If the second file raises (no original, or more
than one), the first file stays patched and the second is unchanged, and
``gen_models.sh`` stops there. A rerun recovers once the cause is fixed: the
patched file is detected and left alone (``patch_xsd`` returns ``False``),
and the other file is patched. A file holding a mixed state (the original
beside a patched line, two patched lines, or the patched attribute without
its comment) raises on every rerun. Restore that file, from git for the
checked-in copies or from www.w3.org for a fresh download, and run again.
Each write is a plain ``write_text``, not a write-and-rename, so an I/O error
during a write can also leave a partial file. Restore it the same way.
"""

from pathlib import Path
import sys


XSD_FILES = ("scxml-module-external.xsd", "scxml-external-strict.xsd")
ORIGINAL = '<xsd:attribute name="delay" type="Duration.datatype" default="0s"/>'
PATCHED = '<xsd:attribute name="delay" type="Duration.datatype"/>'
COMMENT = '<!-- scjson CONV-J-8: W3C default="0s" removed -->'
PATCHED_LINE = PATCHED + " " + COMMENT


def patch_xsd(path: Path) -> bool:
    """Remove the ``send`` ``delay`` default from one XSD file in place.

    The CONV-J-8 comment is put at the end of the same line, so no line of the
    file moves and line citations into the XSD stay valid. A file that already
    carries the patched line and no original is left unchanged.

    @param path: XSD file to patch.
    @returns: ``True`` if the file was rewritten, ``False`` if it was already
        patched.
    @raises ValueError: if the original attribute does not occur exactly once,
        or the file carries both the original and the patched form.
    """
    source = path.read_text(encoding="utf-8")
    count = source.count(ORIGINAL)
    if count == 0 and source.count(PATCHED_LINE) == 1 and source.count(PATCHED) == 1:
        return False
    if count != 1 or PATCHED in source:
        raise ValueError(
            f"Expected exactly one W3C send delay default in {path}, found {count}"
        )
    path.write_text(source.replace(ORIGINAL, PATCHED_LINE), encoding="utf-8", newline="\n")
    return True


def main(argv: list[str]) -> int:
    """Run the patch step on the repository XSD copies.

    @param argv: command-line arguments after the program name.
    @returns: process exit status.
    """
    if argv != ["--xsd"]:
        print("usage: python patch_send_delay.py --xsd", file=sys.stderr)
        return 2
    xsd_dir = Path(__file__).resolve().parent.parent / "xsd"
    for name in XSD_FILES:
        patch_xsd(xsd_dir / name)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
