"""Read and write the Phase 01 PPTX baseline and match native object identities.

Agent Name: scjson-pptx-package

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""

from base64 import b64decode, b64encode
from binascii import Error as Base64Error
from collections.abc import Iterable
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import json
import posixpath
import re
from urllib.parse import unquote, urlsplit
from uuid import UUID, uuid4
from zipfile import BadZipFile, ZIP_DEFLATED, ZipFile

from lxml import etree as ET


NS = "urn:scjson:pptx:baseline:1"
PK = "{http://schemas.openxmlformats.org/package/2006/relationships}"
TYPES = "{http://schemas.openxmlformats.org/package/2006/content-types}"
REL_URI = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
RID = f"{{{REL_URI}}}id"
P = "{http://schemas.openxmlformats.org/presentationml/2006/main}"
DS = "{http://schemas.openxmlformats.org/officeDocument/2006/customXml}"
MAX_FILE = 32 * 1024**2
MAX_EXPANDED = 128 * 1024**2
MAX_ENTRIES = 4096
TAG_FIELDS = ("view", "sheet", "role", "pair")


class PackageError(ValueError):
    """A PPTX package or requested scope cannot be admitted.

    :param code: Stable diagnostic code.
    :param detail: Optional offending part or logical object locator.
    """

    def __init__(self, code: str, detail: str = ""):
        self.code = code
        self.detail = detail
        super().__init__(f"{code}: {detail}" if detail else code)


def _digest(data):
    return sha256(data).hexdigest().upper()


def _json_object(data):
    def pairs(items):
        result = dict(items)
        if len(result) != len(items):
            raise ValueError("duplicate JSON key")
        return result

    def nonfinite(_):
        raise ValueError("nonfinite JSON number")

    value = json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=nonfinite)
    if not isinstance(value, dict):
        raise ValueError("expected a JSON object")
    return value


def _identifier(value):
    return isinstance(value, str) and bool(re.fullmatch(r"[A-Z0-9][A-Z0-9_./:-]*", value))


def _decode_payload(node):
    if node["encoding"] != "base64":
        raise PackageError("unsupported-baseline-encoding")
    payload = b64decode(node["scjson"], validate=True)
    if _digest(payload) != node["digest"]:
        raise PackageError("chart-digest-mismatch", node["id"])
    _json_object(payload)
    return payload


def _validate_manifest(value):
    if type(value["version"]) is not int or value["version"] != 1:
        raise PackageError("unsupported-manifest-version")
    if str(UUID(value["instance"])).upper() != value["instance"]:
        raise ValueError("export instance must be a canonical uppercase UUID")
    views = value["views"]
    if not isinstance(views, list) or not views or len(views) != len(set(views)) or set(views) - {"TABULAR", "BUBBLE"}:
        raise ValueError("expected one or both views")
    if value["scope"] not in ("complete", "selected"):
        raise ValueError("unknown export scope")
    records = value["charts"]
    if not isinstance(records, list) or not records:
        raise ValueError("expected at least one saved chart")
    charts = {}
    for record in records:
        key = record["id"]
        if not isinstance(key, str) or not key or key in charts:
            raise ValueError("invalid or duplicate chart ID")
        charts[key] = _decode_payload(record)
    roots = value["roots"]
    if not isinstance(roots, list) or not roots or len(roots) != len(set(roots)) or set(roots) - charts.keys():
        raise ValueError("invalid root chart IDs")
    if not isinstance(value["positions"], dict):
        raise ValueError("expected authored position data")

    objects, pairs = value["objects"], value["pairs"]
    omitted = value.get("omitted", [])
    if not isinstance(objects, dict) or not objects or not isinstance(pairs, dict) or not isinstance(omitted, list):
        raise ValueError("invalid object or pair inventory")
    if len(omitted) != len(set(omitted)) or not set(omitted) <= objects.keys() or (omitted and value["scope"] != "selected"):
        raise ValueError("invalid omitted object set")
    for key, obj in objects.items():
        if (not _identifier(key) or obj["chart"] not in charts or not isinstance(obj["host"], dict) or not obj["host"]
                or obj["view"] not in views or not _identifier(obj["role"]) or not _identifier(obj["sheet"])):
            raise ValueError(f"invalid object locator {key}")
        if "pair" in obj and key not in pairs.get(obj["pair"], []):
            raise ValueError(f"undeclared pair on {key}")
    for key, members in pairs.items():
        if not _identifier(key) or not isinstance(members, list) or len(members) != 2 or len(set(members)) != 2:
            raise ValueError(f"invalid pair {key}")
        left, right = (objects[member] for member in members)
        if (left["chart"] != right["chart"] or left["view"] != right["view"]
                or left["sheet"] == right["sheet"] or {left["role"], right["role"]} != {"INPUT", "OUTPUT"}
                or any(obj.get("pair") != key for obj in (left, right))):
            raise ValueError(f"inconsistent pair {key}")
    return charts


@dataclass(frozen=True)
class Baseline:
    """An export manifest identified by the digest of its exact UTF-8 bytes.

    :param payload: Manifest bytes in the Phase 01 format.
    """

    payload: bytes
    instance: str = field(init=False)
    digest: str = field(init=False)
    _manifest: dict = field(init=False, repr=False, compare=False)
    _charts: dict[str, bytes] = field(init=False, repr=False, compare=False)

    def __post_init__(self):
        if not isinstance(self.payload, bytes) or len(self.payload) > MAX_EXPANDED:
            raise PackageError("baseline-size")
        try:
            manifest = _json_object(self.payload)
            charts = _validate_manifest(manifest)
        except PackageError:
            raise
        except (ValueError, TypeError, AttributeError, KeyError, RecursionError) as exc:
            raise PackageError("invalid-baseline", str(exc)) from exc
        object.__setattr__(self, "_manifest", manifest)
        object.__setattr__(self, "_charts", charts)
        object.__setattr__(self, "instance", manifest["instance"])
        object.__setattr__(self, "digest", _digest(self.payload))

    def object_tags(self, key: str) -> dict[str, str]:
        """Return the native PowerPoint tags for a manifest object.

        :param key: An object key from this export baseline.
        :return: Case-stable tag keys and values for the native object.
        """
        try:
            obj = self._manifest["objects"][key]
        except KeyError as exc:
            raise PackageError("unknown-object", key) from exc
        return {"SCJSON_INSTANCE": self.instance, "SCJSON_BASELINE": self.digest, "SCJSON_OBJECT": key,
                **{"SCJSON_" + name.upper(): obj[name] for name in TAG_FIELDS if name in obj}}

    def manifest(self) -> dict:
        """Return a copy of the parsed manifest for a layout consumer."""
        return deepcopy(self._manifest)


@dataclass(frozen=True)
class ObjectBinding:
    """A verified logical object and its actual location in a deck."""

    key: str
    slide_part: str
    shape_id: str


@dataclass(frozen=True)
class PackageInspection:
    """Verified package evidence for the layout reader or presentation writer."""

    baseline: Baseline
    scope: str
    bindings: tuple[ObjectBinding, ...]
    chart_payloads: dict[str, bytes]
    destinations: dict[str, str]


def _xml(data):
    parser = ET.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    tree = ET.fromstring(data, parser=parser)
    if tree.getroottree().docinfo.doctype:
        raise PackageError("document-type")
    return tree


def _xml_bytes(tree):
    return ET.tostring(tree, encoding="UTF-8", xml_declaration=True)


def _relationship_part(part):
    folder, filename = posixpath.split(part)
    return posixpath.join(folder, "_rels", filename + ".rels")


def _target(part, url):
    parsed = urlsplit(url)
    path = unquote(parsed.path)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment or "\\" in path or not path:
        raise PackageError("invalid-relationship-target", url)
    normalized = posixpath.normpath(posixpath.join(posixpath.dirname(part), path)).lstrip("/")
    if any(ord(c) < 32 for c in path) or normalized in ("", ".", "..") or normalized.startswith("../"):
        raise PackageError("invalid-relationship-target", url)
    return normalized


def _relationships(package, part):
    path = _relationship_part(part)
    root = _xml(package.read(path)) if path in package.NameToInfo else ET.Element(PK+"Relationships", nsmap={None: PK[1:-1]})
    entries = root.findall(PK+"Relationship")
    relations = {node.attrib["Id"]: node for node in entries}
    if len(relations) != len(entries) or root.tag != PK+"Relationships":
        raise PackageError("invalid-relationships", path)
    return root, relations


def _related(package, part, relations, key, kind):
    relation = relations.get(key)
    if relation is None or relation.get("TargetMode", "Internal") != "Internal" or relation.get("Type") != f"{REL_URI}/{kind}":
        raise PackageError("invalid-relationship", f"{part or '/'}:{key}")
    target = _target(part, relation.attrib["Target"])
    if target not in package.NameToInfo:
        raise PackageError("missing-part", target)
    return target


@contextmanager
def _package(data):
    if len(data) > MAX_FILE:
        raise PackageError("package-size")
    try:
        with ZipFile(BytesIO(data)) as package:
            items = package.infolist()
            names = {item.filename.lower() for item in items}
            if len(items) > MAX_ENTRIES or len(names) != len(items) or sum(x.file_size for x in items) > MAX_EXPANDED:
                raise PackageError("package-parts")
            if any(x.flag_bits & 1 for x in items):
                raise PackageError("encrypted-package")
            yield package
    except PackageError:
        raise
    except (BadZipFile, ET.XMLSyntaxError, KeyError, ValueError, TypeError, AttributeError, RuntimeError, OSError) as exc:
        raise PackageError("invalid-package", str(exc)) from exc


def _presentation(package):
    _, rels = _relationships(package, "")
    entries = [key for key, node in rels.items() if node.get("Type") == f"{REL_URI}/officeDocument"]
    if len(entries) != 1:
        raise PackageError("missing-presentation")
    part = _related(package, "", rels, entries[0], "officeDocument")
    root = _xml(package.read(part))
    if root.tag != P+"presentation":
        raise PackageError("missing-presentation", part)
    return part, root


def _attached_baseline(package, part, root, rels):
    found = None
    for data in root.findall(f"{P}custDataLst/{P}custData"):
        destination = _related(package, part, rels, data.attrib[RID], "customXml")
        tree = _xml(package.read(destination))
        if tree.tag != f"{{{NS}}}baseline":
            continue
        if found:
            raise PackageError("multiple-baselines")
        if tree.get("version") != "1" or tree.get("encoding") != "base64" or len(tree):
            raise PackageError("unsupported-baseline-version")
        try:
            payload = b64decode(tree.text or "", validate=True)
        except Base64Error as exc:
            raise PackageError("invalid-baseline", "invalid base64") from exc
        if _digest(payload) != tree.get("sha256"):
            raise PackageError("baseline-digest-mismatch")
        found = Baseline(payload)
    return found


def _bindings(package, part, root, rels, baseline):
    by_key, sheets = {}, {}
    for slide in root.findall(f"{P}sldIdLst/{P}sldId"):
        slide_part = _related(package, part, rels, slide.attrib[RID], "slide")
        slide_root = _xml(package.read(slide_part))
        _, slide_rels = _relationships(package, slide_part)
        for props in slide_root.iter(P+"nvPr"):
            tag_ref = props.find(f"{P}custDataLst/{P}tags")
            if tag_ref is None:
                continue
            tag_part = _related(package, slide_part, slide_rels, tag_ref.attrib[RID], "tags")
            entries = _xml(package.read(tag_part)).findall(P+"tag")
            tags = {item.attrib["name"]: item.attrib["val"] for item in entries}
            if not any(name.startswith("SCJSON_") for name in tags):
                continue
            key = tags.get("SCJSON_OBJECT", "")
            if tags.get("SCJSON_INSTANCE") != baseline.instance:
                raise PackageError("export-instance-mismatch", key)
            if tags.get("SCJSON_BASELINE") != baseline.digest:
                raise PackageError("baseline-digest-mismatch", key)
            if key in by_key:
                raise PackageError("duplicate-object", key)
            expected = baseline.object_tags(key)
            actual = {name: value for name, value in tags.items() if name.startswith("SCJSON_")}
            if len(entries) != len(tags) or actual != expected:
                raise PackageError("object-identity-mismatch", key)
            descriptor = baseline._manifest["objects"][key]
            sheet = (descriptor["chart"], descriptor["view"], descriptor["sheet"])
            if sheets.setdefault(sheet, slide_part) != slide_part:
                raise PackageError("split-sheet", descriptor["sheet"])
            shape = props.getparent().find(P+"cNvPr")
            if shape is None or not shape.get("id"):
                raise PackageError("missing-shape-id", key)
            by_key[key] = ObjectBinding(key, slide_part, shape.attrib["id"])
    return by_key


def inspect_package(data: bytes, *, baseline: Baseline | None = None,
                    selected_objects: Iterable[str] | None = None) -> PackageInspection:
    """Admit a complete export or an explicitly selected fragment.

    :param data: PPTX bytes.
    :param baseline: Exact matching baseline for a copied fragment without one.
    :param selected_objects: The object keys explicitly requested for review.
    :return: Verified identities, chart bytes for intact carriers, and pair destinations.
    """
    scope = None if selected_objects is None else set(selected_objects)
    if scope == set():
        raise PackageError("empty-selection")
    with _package(data) as package:
        part, root = _presentation(package)
        _, rels = _relationships(package, part)
        attached = _attached_baseline(package, part, root, rels)
        if attached and baseline and attached.payload != baseline.payload:
            raise PackageError("baseline-digest-mismatch")
        if not attached and (baseline is None or scope is None):
            raise PackageError("matching-baseline-required")
        verified = attached or baseline
        by_key = _bindings(package, part, root, rels, verified)
    manifest = verified._manifest
    available = manifest["objects"].keys() - set(manifest.get("omitted", []))
    requested = available if scope is None else scope
    if requested - available or by_key.keys() != requested:
        raise PackageError("requested-scope-mismatch")
    destinations = {}
    for one, other in manifest["pairs"].values():
        if one in by_key and other in by_key:
            destinations.update({one: by_key[other].slide_part, other: by_key[one].slide_part})
    return PackageInspection(verified, manifest["scope"] if scope is None else "selected",
                             tuple(by_key.values()), dict(verified._charts) if attached else {}, destinations)


def embed_baseline(data: bytes, baseline: Baseline) -> bytes:
    """Attach a portable baseline to a presentation whose renderer added the object tags.

    :param data: PPTX bytes from the native-object renderer.
    :param baseline: Export baseline for the emitted view or views.
    :return: PPTX bytes with the presentation-level baseline attached.
    """
    with _package(data) as package:
        part, root = _presentation(package)
        root_rels, rels = _relationships(package, part)
        previous = _attached_baseline(package, part, root, rels)
        if previous and previous.payload != baseline.payload:
            raise PackageError("existing-baseline")
        emitted = _bindings(package, part, root, rels, baseline)
        if emitted.keys() != baseline._manifest["objects"].keys() - set(baseline._manifest.get("omitted", [])):
            raise PackageError("requested-scope-mismatch")
        if previous:
            return data
        index = 1
        while any(path in package.NameToInfo for path in (f"customXml/item{index}.xml",
                   f"customXml/itemProps{index}.xml", f"customXml/_rels/item{index}.xml.rels")):
            index += 1
        item = f"customXml/item{index}.xml"
        props = f"customXml/itemProps{index}.xml"
        relation_id = next(f"rId{i}" for i in range(1, len(rels)+2) if f"rId{i}" not in rels)
        ET.SubElement(root_rels, PK+"Relationship", Id=relation_id, Type=REL_URI+"/customXml",
                      Target=posixpath.relpath(item, posixpath.dirname(part) or "."))
        collection = root.find(P+"custDataLst")
        if collection is None:
            collection = ET.Element(P+"custDataLst")
            suffix = {P+"photoAlbum", P+"defaultTextStyle", P+"modifyVerifier", P+"extLst"}
            insert_at = next((i for i, node in enumerate(root) if node.tag in suffix), len(root))
            root.insert(insert_at, collection)
        node = ET.Element(P+"custData", {RID: relation_id})
        collection.insert(len(collection.findall(P+"custData")), node)
        store_item = ET.Element(DS+"datastoreItem", {DS+"itemID": "{"+str(uuid4()).upper()+"}"}, nsmap={"ds": DS[1:-1]})
        ET.SubElement(store_item, DS+"schemaRefs")
        item_rels = ET.Element(PK+"Relationships", nsmap={None: PK[1:-1]})
        ET.SubElement(item_rels, PK+"Relationship", Id="rId1", Type=REL_URI+"/customXmlProps",
                      Target=posixpath.basename(props))
        types = _xml(package.read("[Content_Types].xml"))
        ET.SubElement(types, TYPES+"Override", PartName="/"+item, ContentType="application/xml")
        ET.SubElement(types, TYPES+"Override", PartName="/"+props,
                      ContentType="application/vnd.openxmlformats-officedocument.customXmlProperties+xml")
        tree = ET.Element(f"{{{NS}}}baseline", version="1", encoding="base64", sha256=baseline.digest, nsmap={None: NS})
        tree.text = b64encode(baseline.payload).decode("ascii")
        changes = {part: root, _relationship_part(part): root_rels, "[Content_Types].xml": types,
                   item: tree, props: store_item, _relationship_part(item): item_rels}
        output = BytesIO()
        with ZipFile(output, "w", compression=ZIP_DEFLATED) as result:
            for path in package.namelist():
                if path not in changes:
                    result.writestr(path, package.read(path))
            for path, document in changes.items():
                result.writestr(path, _xml_bytes(document))
    payload = output.getvalue()
    inspect_package(payload)
    return payload
