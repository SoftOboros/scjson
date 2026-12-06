"""Preview and apply shared positions and view layout from a verified PPTX package.

Agent Name: scjson-pptx-layout

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from collections import defaultdict
from collections.abc import Iterable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field as dataclass_field
from decimal import Decimal, InvalidOperation
import json
import math
import re

from .pptx_package import Baseline, P, PackageError, _package, _xml, inspect_package


DRAW = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
EMU_PER_PIXEL = 9525
TOLERANCE = Decimal("0.01") / Decimal("0.75")
TABLE = "pptx_table_layout"
DRAWING = "transition_drawing"
MISSING = object()
AXES = ("x", "y")
BRANCH_FIELDS = {"tag", "label", "route"}
ROUTE_COMMANDS = {"moveTo": ("start",), "lnTo": ("end",), "cubicBezTo": ("first", "second", "end")}


def _aliases(axis):
    return (f"position_{axis}", f"POSITION_{axis.upper()}", f"position{axis.upper()}",
            f"pos_{axis}", f"pos{axis.upper()}")


def _decimal(value):
    text = str(value).strip()
    if not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d{1,3})?", text):
        raise ValueError(f"Invalid decimal coordinate: {text!r}")
    number = Decimal(text)
    if not number.is_finite() or abs(number) >= 10**10:
        raise ValueError("Coordinate is outside the editable range.")
    return number


def _plain(number):
    text = format(number, "f")
    return (text.rstrip("0").rstrip(".") if "." in text else text) if number else "0"


def _number(value):
    return float(_decimal(value))


def _attrs(node):
    return node.setdefault("other_attributes", {})


def _state(chart, path):
    if not isinstance(path, (list, tuple)) or not path or any(not isinstance(key, str) for key in path):
        raise ValueError("A state locator must give its scoped ID path.")
    container = chart
    for key in path:
        if key.startswith("@"):
            kind, ordinal = key[1:].split(":")
            if kind not in ("state", "parallel", "final", "history") or not ordinal.isdecimal():
                raise ValueError("Invalid anonymous state locator.")
            matches = [container[kind][int(ordinal)]]
            if matches[0].get("id"):
                raise ValueError("Anonymous state identity changed.")
        else:
            matches = [n for kind in ("state", "parallel", "final", "history")
                       for n in container.get(kind, []) if n.get("id") == key]
        if len(matches) != 1:
            raise ValueError(f"State identity is missing or ambiguous: {key}.")
        container = matches[0]
    return container


def _coordinates(attrs, axis):
    found = [(k, attrs[k]) for k in _aliases(axis) if k in attrs]
    if "position" in attrs:
        legacy = attrs["position"]
        if isinstance(legacy, dict):
            found.append(("position", legacy[axis]))
        else:
            x, y = legacy.split(",")
            found.append(("position", x if axis == "x" else y))
    values = {_decimal(value) for _, value in found}
    if len(values) > 1:
        raise ValueError(f"Conflicting state {axis} position spellings.")
    return (next(iter(values)) if found else MISSING), found


def _transition(chart, host):
    source, ordinal, index = host["source"], host["transition"], host["target"]
    if type(ordinal) is not int or ordinal < 0 or type(index) is not int or index < 0:
        raise ValueError("Invalid transition or branch ordinal.")
    owner = _state(chart, source)["transition"][ordinal]
    targets = owner["target"]
    if targets[index] != host["target_id"] or targets.count(host["target_id"]) != 1:
        raise ValueError("Ambiguous transition target mapping.")
    return owner


def _json_attr(node, key, default):
    value = node.get("other_attributes", {}).get(key, default)
    expanded = json.loads(value) if isinstance(value, str) else deepcopy(value)
    if not isinstance(expanded, dict) or expanded.get("version") != 1:
        raise ValueError(f"Expected version 1 {key}.")
    return expanded, isinstance(value, str)


def _drawing_half(chart, host, seed=None):
    direction = host["direction"]
    if direction not in ("local", "outgoing", "incoming"):
        raise ValueError("Invalid branch tag direction.")
    transition = _transition(chart, host)
    drawing, lexical = _json_attr(transition, DRAWING, '{"version":1,"branches":[]}')
    branches = [branch for branch in drawing["branches"] if branch["target"] == host["target_id"]]
    if len(branches) > 1:
        raise ValueError("Expected one drawing branch per authored target.")
    if not branches and seed is None:
        return transition, drawing, lexical, {}
    if not branches:
        branch = {"target": host["target_id"], **{key: {"sheet": sheet} for key, sheet in seed["sheets"].items()}}
        drawing["branches"].append(branch)
    else:
        branch = branches[0]
    if seed is not None:
        for key, sheet in seed["sheets"].items():
            half = branch.setdefault(key, {"sheet": sheet})
            if half["sheet"] != sheet or ("local" in branch and len(seed["sheets"]) > 1):
                raise ValueError("The authored drawing uses another sheet.")
    return transition, drawing, lexical, branch.get(direction, {})


def _branch_point(half, field, seed=None):
    if field.kind == "tag":
        if seed is not None:
            half.setdefault("tag", deepcopy(seed["geometry"]))
        return half.get("tag", {}).get("origin", {})
    if field.kind == "label":
        if seed is not None:
            half.setdefault("label", deepcopy(seed["geometry"]))
        return half.get("label", {})
    if seed is not None:
        half.setdefault("path", deepcopy(seed["geometry"]))
    path = half.get("path")
    if path is None:
        return {}
    *segment, point, _ = field.name.split(".")
    return path["segments"][int(segment[0])][point] if segment else path[point]


@dataclass(frozen=True)
class LayoutField:
    """An authored field addressed by chart, host and property."""

    chart: str
    kind: str
    owner: tuple
    name: str


@dataclass(frozen=True)
class LayoutChange:
    """One proposed field update after comparison with the export."""

    field: LayoutField
    before: object
    after: object
    _seed: dict | None = dataclass_field(default=None, repr=False, compare=False)


@dataclass(frozen=True)
class LayoutConflict:
    """Competing authored or observed values for one layout field."""

    field: LayoutField
    chart_value: object
    deck_values: tuple


@dataclass(frozen=True)
class LayoutReview:
    """Accepted candidates and diagnostics, with a read-only chart snapshot for apply."""

    changes: tuple[LayoutChange, ...]
    diagnostics: tuple[str, ...]
    _documents: dict
    conflicts: tuple[LayoutConflict, ...] = ()

    def apply(self, accepted: Iterable[LayoutField]) -> dict:
        """Apply only selected fields to a copy of the reviewed SCJSON.

        :param accepted: Explicit list of reviewed field identifiers.
        :return: Updated chart documents. The caller still owns persistence.
        """
        wanted = set(accepted)
        if wanted - {change.field for change in self.changes}:
            raise PackageError("unreviewed-layout-field")
        documents = deepcopy(self._documents)
        for change in self.changes:
            if change.field in wanted:
                _write(documents[change.field.chart], change.field, change.after, change._seed)
        return documents


def _tag_host(field):
    source, ordinal, branch, target, direction = field.owner
    return {"source": source, "transition": ordinal, "target": branch, "target_id": target, "direction": direction}


def _saved(doc, field):
    if field.kind == "state":
        node = _state(doc, field.owner)
        return _coordinates(node.get("other_attributes", {}), field.name)[0]
    if field.kind in BRANCH_FIELDS:
        half = _drawing_half(doc, _tag_host(field))[3]
        point = _branch_point(half, field)
        axis = field.name.rsplit(".", 1)[-1]
        return _decimal(point[axis]) if axis in point else MISSING
    layout, _ = _json_attr(doc, TABLE, {"version": 1, "tables": {}})
    return layout["tables"].get(field.owner[0], {}).get(field.name, MISSING)


def _write(doc, field, value, seed=None):
    if field.kind == "state":
        attrs = _attrs(_state(doc, field.owner))
        _, found = _coordinates(attrs, field.name)
        for key, old in found or [(f"position_{field.name}", "")]:
            output = _plain(_decimal(value)) if isinstance(old, str) else _number(value)
            if key == "position":
                if isinstance(attrs[key], dict):
                    attrs[key][field.name] = output
                else:
                    parts = attrs[key].split(",")
                    parts[AXES.index(field.name)] = output
                    attrs[key] = ",".join(parts)
            else:
                attrs[key] = output
    elif field.kind in BRANCH_FIELDS:
        transition, drawing, lexical, half = _drawing_half(doc, _tag_host(field), seed)
        point = _branch_point(half, field, seed)
        point[field.name.rsplit(".", 1)[-1]] = _number(value)
        _attrs(transition)[DRAWING] = json.dumps(drawing, separators=(",", ":"), ensure_ascii=False) if lexical else drawing
    else:
        layout, _ = _json_attr(doc, TABLE, {"version": 1, "tables": {}})
        layout["tables"].setdefault(field.owner[0], {})[field.name] = deepcopy(value)
        _attrs(doc)[TABLE] = json.dumps(layout, separators=(",", ":"), ensure_ascii=False)


def _compose(left, right):
    a, b, c, d, x, y = left
    e, f, g, h, u, v = right
    return (a*e+c*f, b*e+d*f, a*g+c*h, b*g+d*h, a*u+c*v+x, b*u+d*v+y)


def _inverse(matrix):
    a, b, c, d, x, y = matrix
    determinant = a*d-b*c
    if abs(determinant) < 1e-12:
        raise ValueError("Singular sheet frame.")
    return (d/determinant, -b/determinant, -c/determinant, a/determinant,
            (c*y-d*x)/determinant, (b*x-a*y)/determinant)


def _pair(node, key, axes):
    child = node.find(DRAW+key)
    if child is None:
        raise ValueError(f"Missing native transform {key}.")
    return tuple(int(child.attrib[axis])/EMU_PER_PIXEL for axis in axes)


def _xfrm(element):
    for selector in (f"{P}spPr/{DRAW}xfrm", f"{P}grpSpPr/{DRAW}xfrm", P+"xfrm"):
        node = element.find(selector)
        if node is not None:
            return node
    raise ValueError("Missing native object transform.")


def _matrix(element, group=False):
    node = _xfrm(element)
    x, y = _pair(node, "off", AXES)
    w, h = _pair(node, "ext", ("cx", "cy"))
    scale_x = -1 if node.get("flipH", "0") in ("1", "true") else 1
    scale_y = -1 if node.get("flipV", "0") in ("1", "true") else 1
    phi = math.radians(int(node.get("rot", "0"))/60000)
    a, b, c, d = math.cos(phi)*scale_x, math.sin(phi)*scale_x, -math.sin(phi)*scale_y, math.cos(phi)*scale_y
    transform = (a, b, c, d, x+w/2-(a*w+c*h)/2, y+h/2-(b*w+d*h)/2)
    if group:
        u, v = _pair(node, "chOff", AXES)
        cw, ch = _pair(node, "chExt", ("cx", "cy"))
        if min(cw, ch) <= 0:
            raise ValueError("Singular enclosing group.")
        transform = _compose(transform, (w/cw, 0, 0, h/ch, -u*w/cw, -v*h/ch))
    return transform, w, h


def _native_matrix(element):
    transform, w, h = _matrix(element)
    for group in element.iterancestors(P+"grpSp"):
        transform = _compose(_matrix(group, True)[0], transform)
    return transform, w, h


def _frame(element, width, height):
    transform, w, h = _native_matrix(element)
    if min(w, h, width, height) <= 0:
        raise ValueError("Singular sheet frame.")
    return _inverse(_compose(transform, (w/width, 0, 0, h/height, 0, 0)))


def _index_slides(package, bindings):
    roots, result = {}, {}
    for binding in bindings:
        if binding.slide_part not in roots:
            roots[binding.slide_part] = _xml(package.read(binding.slide_part))
        matches = roots[binding.slide_part].xpath(
            ".//*[local-name()='cNvPr' and namespace-uri()=$p and @id=$id]",
            p=P[1:-1], id=binding.shape_id)
        if len(matches) != 1:
            raise ValueError(f"Native object identity is ambiguous: {binding.key}.")
        result[binding.key] = (binding.slide_part, matches[0].getparent().getparent())
    return result


def _sheet(descriptor):
    return tuple(descriptor[key] for key in ("chart", "view", "sheet"))


def _check_pair(descriptor, objects, pairs):
    host = descriptor["host"]
    left, right = (objects[key] for key in pairs[descriptor["pair"]])
    for member in (left, right):
        other = member["host"]
        expected = "outgoing" if member["role"] == "OUTPUT" else "incoming"
        if other.get("direction") != expected or any(
            other.get(key) != host.get(key) for key in ("source", "transition", "target", "target_id")
        ):
            raise ValueError("Paired tags do not identify the same authored branch.")


def _assert_tag_order(original, current, field):
    host = _tag_host(field)
    old = _state(original, host["source"])["transition"]
    new = _state(current, host["source"])["transition"]
    identity = _behavior(old[host["transition"]], "transition")
    siblings = [index for index, row in enumerate(old) if _behavior(row, "transition") == identity]
    if len(siblings) > 1 and any(old[index] != new[index] for index in siblings):
        raise ValueError("Ambiguous transition order for indistinguishable siblings.")


def _path_order(doc, host):
    path = _drawing_half(doc, host)[3].get("path")
    return tuple(segment["kind"] for segment in path["segments"]) if path else None


def _changed(value, original, native):
    if isinstance(value, (dict, list)):
        if isinstance(value, dict) and isinstance(original, dict) and value.keys() == original.keys():
            return any(_changed(v, original[k], native) for k, v in value.items())
        if isinstance(value, list) and isinstance(original, list) and len(value) == len(original):
            return any(_changed(v, o, native) for v, o in zip(value, original))
        return value != original
    if isinstance(value, (float, int, Decimal)) and isinstance(original, (float, int, Decimal)):
        return abs(_decimal(value)-_decimal(original)) > (TOLERANCE if native else 0)
    return value != original


def _branch_owner(host):
    return tuple(host["source"]), host["transition"], host["target"], host["target_id"], host["direction"]


def _route_points(element, matrix, w, h):
    paths = list(element.iter(DRAW+"path"))
    if len(paths) != 1:
        raise ValueError("Expected one editable freeform path.")
    path = paths[0]
    path_width, path_height = int(path.get("w", "0")), int(path.get("h", "0"))
    if min(path_width, path_height) <= 0:
        raise ValueError("Invalid freeform coordinate extent.")
    a, b, c, d, x, y = matrix
    geometry, commands = {}, []
    for i, command in enumerate(path):
        kind = command.tag.removeprefix(DRAW)
        nodes = command.findall(DRAW+"pt")
        expected = ROUTE_COMMANDS.get(kind, ())
        if not expected or len(nodes) != len(expected) or ((i == 0) != (kind == "moveTo")):
            raise ValueError("Unsupported freeform segment sequence.")
        commands.append(kind)
        for name, point in zip(expected, nodes):
            u = int(point.get("x")) * w / path_width
            v = int(point.get("y")) * h / path_height
            base = f"{i - 1}.{name}" if i else name
            geometry[f"{base}.x"] = round(a*u + c*v + x, 8)
            geometry[f"{base}.y"] = round(b*u + d*v + y, 8)
    return commands, geometry


def _observations(chart, descriptor, observation, element, frame, issues):
    host, kind, values = descriptor["host"], observation["kind"], observation["values"]
    if "caption" in values and _cell(element) != values["caption"]:
        issues.append("Chart-derived caption changed.")
    if kind == "caption":
        return
    transform, w, h = _native_matrix(element)
    transform = _compose(frame, transform)
    if kind == "route":
        commands, geometry = _route_points(element, transform, w, h)
        if commands != values["commands"] or geometry.keys() != values["points"].keys():
            raise ValueError("The route changes its segment sequence.")
        for name, point in geometry.items():
            yield LayoutField(chart, kind, _branch_owner(host), name), point, values["points"][name], True
        return
    a, b, c, d, x, y = transform
    sx, sy = math.hypot(a, b), math.hypot(c, d)
    angle = math.radians(_number(values.get("rotation", 0)))
    cosine, sine = math.cos(angle), math.sin(angle)
    if min(sx, sy) <= 0 or max(abs(a/sx-cosine), abs(b/sx-sine), abs(c/sy+sine), abs(d/sy-cosine)) > 1e-6:
        raise ValueError("The object changes orientation relative to its sheet.")
    origin = {"x": round(x + (a*w+c*h-sx*w)/2, 8), "y": round(y + (b*w+d*h-sy*h)/2, 8)}
    if "size" in values and _changed([round(w*sx, 8), round(h*sy, 8)], values["size"], True):
        raise ValueError("The object changes size relative to its sheet.")
    if kind == "state":
        for axis in values.get("axes", AXES):
            yield LayoutField(chart, kind, tuple(host["state"]), axis), origin[axis], values["origin"][axis], True
    elif kind in ("tag", "label"):
        for axis in AXES:
            yield LayoutField(chart, kind, _branch_owner(host), axis), origin[axis], values["origin"][axis], True
    elif kind == "table":
        yield from _table_observations(chart, host["table"], element, transform, origin, observation, issues)
    else:
        raise ValueError(f"Unsupported editable object kind {kind}.")


def _cell(cell):
    return "".join(t.text or "" for t in cell.iter(DRAW+"t"))


def _table_observations(chart, owner, element, matrix, origin, observation, issues):
    values = observation["values"]
    a, _, _, d, _, _ = matrix
    table, = element.iter(DRAW+"tbl")
    widths = [round(int(col.get("w"))/EMU_PER_PIXEL*a, 8) for col in table.findall(f"{DRAW}tblGrid/{DRAW}gridCol")]
    rows = {}
    heights = {}
    for row in table.findall(DRAW+"tr"):
        cells = row.findall(DRAW+"tc")
        if len(cells) != len(widths):
            raise ValueError("Unexpected native table cell count.")
        key = _cell(cells[0]).strip()
        if not key or key in rows:
            raise ValueError("Missing or duplicate native table row identity.")
        rows[key] = cells
        heights[key] = round(int(row.get("h"))/EMU_PER_PIXEL*d, 8)
    if rows.keys() != set(values["row_order"]) or len(widths) != len(values["column_widths"]):
        raise ValueError("The native table no longer covers the reviewed rows and columns.")
    for row, captions in observation.get("captions", {}).items():
        if any(_cell(rows[row][int(column)]) != expected for column, expected in captions.items()):
            issues.append(f"Chart-derived table text changed in {row}.")
    for name, value in (("origin", origin), ("row_order", list(rows)), ("column_widths", widths), ("row_heights", heights)):
        yield LayoutField(chart, "table", (owner,), name), value, values[name], name != "row_order"
    for cell in observation.get("coordinate_cells", []):
        row, column, axis = cell["row"], cell["column"], cell["axis"]
        if axis not in AXES or type(column) is not int or not 0 < column < len(widths):
            raise ValueError("Invalid coordinate cell mapping.")
        field = LayoutField(chart, "state", tuple(cell["state"]), axis)
        try:
            value = _decimal(_cell(rows[row][column]))
        except ValueError:
            issues.append(f"Invalid {axis} coordinate in row {row}.")
            continue
        yield field, value, _decimal(cell["baseline"]), False


def _behavior(doc, owner="root"):
    result = deepcopy(doc)

    def walk(node, host):
        attrs = node.get("other_attributes", {})
        keys = {
            "root": (TABLE,), "transition": (DRAWING,),
        }.get(host, ("position", *_aliases("x"), *_aliases("y")))
        for key in keys:
            attrs.pop(key, None)
        if not attrs:
            node.pop("other_attributes", None)
        for kind in ("state", "parallel", "final", "history", "transition"):
            for child in node.get(kind, []):
                walk(child, kind)
    walk(result, owner)
    return result


def review_layout(data: bytes, *, baseline: Baseline | None = None,
                  selected_objects: Iterable[str] | None = None, current: Mapping | None = None) -> LayoutReview:
    """Preview edits with no persistence or chart execution.

    :param data: An intact baseline-bearing deck or a pasted fragment.
    :param baseline: Matching export baseline when the fragment lost its carrier.
    :param selected_objects: Explicit object scope, including intact sheet frames for edited objects.
    :param current: Current chart documents keyed by chart ID when reviewing against a host.
    :return: Verified changes and review diagnostics.
    """
    admitted = inspect_package(data, baseline=baseline, selected_objects=selected_objects)
    if current is None and not admitted.chart_payloads:
        raise PackageError("fragment-current-required")
    manifest = admitted.baseline.manifest()
    original = {key: json.loads(admitted.baseline._charts[key])
                for key in {manifest["objects"][binding.key]["chart"] for binding in admitted.bindings}}
    if current is None and admitted.chart_payloads:
        original.update({key: json.loads(blob) for key, blob in admitted.chart_payloads.items()})
    documents = deepcopy(original if current is None else dict(current))
    wanted = {manifest["objects"][binding.key]["chart"] for binding in admitted.bindings}
    for chart in wanted:
        if chart not in documents or _behavior(original[chart]) != _behavior(documents[chart]):
            return LayoutReview((), (f"Stale chart behavior for {chart}.",), documents)

    candidates = defaultdict(list)
    seeds = {}
    diagnostics, conflicts = [], []
    objects = manifest["objects"]
    descriptions = manifest["positions"].get("observations", {})
    if not isinstance(descriptions, dict) or any(
        key not in objects or not isinstance(item, dict) or not isinstance(item.get("kind"), str)
        for key, item in descriptions.items()
    ):
        raise PackageError("invalid-layout-observations")
    with _package(data) as package:
        native = _index_slides(package, admitted.bindings)
        frames = {}
        for key, observation in descriptions.items():
            if key in native and observation["kind"] == "frame":
                slide, element = native[key]
                frame_key = (slide, _sheet(objects[key]))
                if frame_key in frames:
                    frames[frame_key] = None
                    diagnostics.append(f"{key}: duplicate sheet frame.")
                    continue
                try:
                    frames[frame_key] = _frame(element, *observation["dimensions"])
                except (ValueError, KeyError, TypeError) as exc:
                    frames[frame_key] = None
                    diagnostics.append(f"{key}: {exc}")
        for key, (slide, element) in native.items():
            observation = descriptions.get(key)
            if not observation or observation["kind"] == "frame":
                continue
            issues = []
            try:
                descriptor = objects[key]
                frame = frames.get((slide, _sheet(descriptor)))
                if frame is None:
                    raise ValueError("An intact sheet frame is required.")
                if observation["kind"] == "tag":
                    _check_pair(descriptor, objects, manifest["pairs"])
                observed = list(_observations(descriptor["chart"], descriptor, observation, element, frame, issues))
                for field, value, initial, physical in observed:
                    if _changed(value, initial, physical):
                        candidates[field].append((value, physical))
                        seeds[field] = observation.get("seed")
            except (ValueError, TypeError, KeyError, IndexError, InvalidOperation) as exc:
                issues.append(str(exc))
            diagnostics.extend(f"{key}: {issue}" for issue in issues)

    changes = []
    for field, values in candidates.items():
        try:
            before, saved = _saved(original[field.chart], field), _saved(documents[field.chart], field)
            if field.kind in BRANCH_FIELDS:
                _assert_tag_order(original[field.chart], documents[field.chart], field)
            if field.kind == "route":
                host = _tag_host(field)
                if _path_order(original[field.chart], host) != _path_order(documents[field.chart], host):
                    raise ValueError("The current chart changes the route's segment sequence.")
            chart_value = None if saved is MISSING else saved
            value, physical = min(values, key=lambda candidate: candidate[1])
            if any(_changed(v, value, native or physical) for v, native in values):
                diagnostics.append(f"{field}: conflicting edits between views.")
                conflicts.append(LayoutConflict(field, chart_value, tuple(v for v, _ in values)))
                continue
            if saved is not MISSING and not _changed(value, saved, physical):
                continue
            if _changed(saved, before, False):
                diagnostics.append(f"{field}: position changed in both the chart and deck.")
                conflicts.append(LayoutConflict(field, chart_value, (value,)))
                continue
            seed = seeds[field]
            if field.kind in BRANCH_FIELDS and seed:
                # Check that the candidate can be written before exposing it for selection.
                half = _drawing_half(deepcopy(documents[field.chart]), _tag_host(field), seed)[3]
                _branch_point(half, field, seed)
            changes.append(LayoutChange(field, chart_value, value, seed))
        except (ValueError, TypeError, KeyError, IndexError, InvalidOperation) as exc:
            diagnostics.append(f"{field}: {exc}")
    return LayoutReview(tuple(changes), tuple(diagnostics), documents, tuple(conflicts))
