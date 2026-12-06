"""Render canonical SCJSON as a portable, editable PowerPoint presentation.

Agent Name: scjson-pptx-render

Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
"""
from base64 import b64encode
from collections import defaultdict, deque
from dataclasses import dataclass, field
from io import BytesIO
import json
from math import hypot
from textwrap import wrap
from uuid import uuid4

from lxml import etree
from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.dml import MSO_LINE_DASH_STYLE
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, MSO_AUTO_SIZE, PP_ALIGN
from pptx.opc.constants import CONTENT_TYPE, RELATIONSHIP_TYPE
from pptx.opc.package import Part
from pptx.opc.packuri import PackURI
from pptx.oxml.xmlchemy import OxmlElement
from pptx.util import Emu, Pt

from .executable_keys import validate_executable_keys
from .pptx_layout import AXES, DRAW, DRAWING, EMU_PER_PIXEL, MISSING, TABLE, _coordinates, _json_attr, _number, _plain
from .pptx_package import Baseline, MAX_EXPANDED, P, RID, PackageError, _digest, _json_object, embed_baseline
from .pydantic.generated import Scxml


VIEWS = {"tabular": ("TABULAR",), "bubble": ("BUBBLE",), "both": ("TABULAR", "BUBBLE")}
STATE_KINDS = ("state", "parallel", "final", "history")
PAGE = (1280, 720)
FRAME = (1168, 606)
STATE_SIZE = (178, 64)
TAG_SIZE = (142, 30)
TABLE_WIDTHS = [76, 186, 68, 68, 135, 158, 181]
COLORS = {"state": "DCEAFF", "parallel": "E1DDF9", "final": "BCECD9",
          "history": "FFF1C4", "tag": "CFECE8"}


def _json(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _text(value):
    return " ".join("".join(char for char in str(value) if char.isprintable() or char.isspace()).split())


def _point(x, y):
    return {"x": x, "y": y}


def _xy(point):
    return tuple(_number(point[axis]) for axis in AXES)


def _px(value):
    return Emu(round(value * EMU_PER_PIXEL))


def _rgb(value):
    return RGBColor.from_string(value)


def _children(node):
    queues = {kind: deque(node.get(kind, [])) for kind in STATE_KINDS}
    for kind in node.get("state_order", node.get("region_order", [])) or []:
        if kind not in queues or not queues[kind]:
            raise ValueError("Invalid structural order.")
        yield kind, queues[kind].popleft()
    for kind, children in queues.items():
        for child in children:
            yield kind, child


def _route(start, end, *handles):
    segment = {"kind": "line", "end": end}
    if handles:
        segment.update(kind="cubic", first=handles[0], second=handles[1])
    return {"start": start, "segments": [segment], "from": "free", "to": "free"}


def _commands(path):
    result = [("moveTo", {"start": path["start"]})]
    for segment in path["segments"]:
        if segment["kind"] == "line":
            result.append(("lnTo", {"end": segment["end"]}))
        elif segment["kind"] == "cubic":
            result.append(("cubicBezTo", {key: segment[key] for key in ("first", "second", "end")}))
        else:
            raise ValueError("Only line and cubic path segments are supported.")
    if len(result) < 2:
        raise ValueError("A route needs a segment.")
    for _, points in result:
        for point in points.values():
            _xy(point)
    return result


def _set_text(frame, value, size=14, *, bold=False, wrap=True):
    frame.text = value
    frame.word_wrap = wrap
    frame.auto_size = MSO_AUTO_SIZE.NONE
    frame.vertical_anchor = MSO_ANCHOR.MIDDLE
    for paragraph in frame.paragraphs:
        paragraph.font.name = "Aptos"
        paragraph.font.size = Pt(max(size, 6))
        paragraph.font.bold = bold
        paragraph.font.color.rgb = _rgb("172F48")


@dataclass
class _Mark:
    key: str
    role: str
    host: dict
    observation: dict
    rect: tuple
    style: str
    caption: str = ""
    geometry: object = None
    link: object = None
    pair: str | None = None
    auto_caption: bool = False
    leader: tuple | None = None


def _caption_size(caption):
    # Reserve space for 11 pt text, paragraph margins, and wrapped guard expressions.
    columns = min(44, max(1, len(caption)))
    rows = len(wrap(caption, width=columns, break_on_hyphens=False)) or 1
    return max(44, columns * 8.4 + 12), 20 * rows + 8


def _route_polyline(commands):
    start = _xy(commands[0][1]["start"])
    points = [start]
    for kind, coords in commands[1:]:
        end = _xy(coords["end"])
        if kind == "cubicBezTo":
            first, second = _xy(coords["first"]), _xy(coords["second"])
            for i in range(1, 12):
                t = i / 12
                points.append(tuple((1-t)**3*a + 3*(1-t)**2*t*b + 3*(1-t)*t*t*c + t**3*d
                                    for a, b, c, d in zip(start, first, second, end)))
        points.append(end)
        start = end
    return points


def _hits_box(start, end, box):
    # Clip the segment to both slabs of a padded caption rectangle.
    left, top, width, height = box
    lo, hi = 0, 1
    for a, b, low, high in zip(start, end, (left-3, top-3), (left+width+3, top+height+3)):
        if a == b:
            if not low <= a <= high:
                return False
            continue
        t, u = (low-a)/(b-a), (high-a)/(b-a)
        lo, hi = max(lo, min(t, u)), min(hi, max(t, u))
        if lo > hi:
            return False
    return True


def _place_local_captions(sheet):
    labels = [mark for mark in sheet.marks if mark.auto_caption]
    if not labels:
        return
    occupied = [mark.rect for mark in sheet.marks if mark.style != "route" and not mark.auto_caption]
    paths = {mark.key: _route_polyline(mark.geometry) for mark in sheet.marks if mark.style == "route"}
    segments = [pair for path in paths.values() for pair in zip(path, path[1:])]
    for mark in labels:
        path = paths["ROUTE-" + mark.key.removeprefix("LABEL-")]
        width, height = _caption_size(mark.caption)
        # Try the middle of the route first, with progressively more distant alternatives.
        lengths = [hypot(q[0]-p[0], q[1]-p[1]) for p, q in zip(path, path[1:])]
        anchors = []
        for fraction in (.5, .3, .7, .1, .9):
            distance = sum(lengths)*fraction
            for a, b, length in zip(path, path[1:], lengths):
                if distance <= length:
                    t = distance/length if length else 0
                    anchors.append(tuple(v + (w-v)*t for v, w in zip(a, b)))
                    break
                distance -= length
        best = None
        for radius in (5, 16, 32, 64, 112):
            for order, (x, y) in enumerate(anchors):
                for dx, dy in ((0,-1), (0,1), (-1,0), (1,0), (-1,-1), (1,-1), (-1,1), (1,1)):
                    left, top = x-width/2+dx*(width/2+radius), y-height/2+dy*(height/2+radius)
                    rect = left, top, width, height
                    overlaps = sum(left < ox+ow+4 and ox < left+width+4 and
                                   top < oy+oh+4 and oy < top+height+4 for ox, oy, ow, oh in occupied)
                    if best and overlaps > best[0][0]:
                        continue
                    crossings = sum(_hits_box(p, q, rect) for p, q in segments)
                    outside = (max(0,-left) + max(0,-top) + max(0,left+width-FRAME[0])
                               + max(0,top+height-FRAME[1]))
                    edge = (min(max(left+2,x),left+width-2), min(max(top+2,y),top+height-2))
                    leader_blocked = sum(_hits_box((x,y), edge, other) for other in occupied)
                    score = (overlaps, crossings, outside, leader_blocked, hypot(edge[0]-x,edge[1]-y)+order*2)
                    if best is None or score < best[0]:
                        best = score, rect, ((x, y), edge)
            if best[0][:4] == (0, 0, 0, 0) and best[0][4] < radius + 10:
                break
        _, mark.rect, mark.leader = best
        x, y, w, h = mark.rect
        mark.observation["values"].update(origin=_point(x, y), size=[w, h])
        occupied.append(mark.rect)
        segments.append(mark.leader)


@dataclass(eq=False)
class _Sheet:
    key: str
    view: str
    title: str
    marks: list = field(default_factory=list)
    tag_counts: dict = field(default_factory=lambda: defaultdict(int))

    def draw(self, slide):
        margin, top = 50, 80
        x0, y0, x1, y1 = 0, 0, *FRAME
        for mark in self.marks:
            x, y, w, h = mark.rect
            x0, y0 = min(x0, x), min(y0, y)
            x1, y1 = max(x1, x+w), max(y1, y+h)
        scale = min(1.0, (PAGE[0]-2*margin)/(x1-x0), (PAGE[1]-top-20)/(y1-y0))

        def box(x, y, w, h):
            return tuple(map(_px, (margin+(x-x0)*scale, top+(y-y0)*scale, w*scale, h*scale)))

        title = slide.shapes.add_textbox(_px(margin), _px(24), _px(1170), _px(42))
        _set_text(title.text_frame, self.title, 25, bold=True)
        frame = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *box(0, 0, *FRAME))
        frame.fill.background()
        frame.line.fill.background()
        yield _Mark(f"FRAME-{self.key}", "FRAME", {"frame": self.key},
                    {"kind": "frame", "dimensions": list(FRAME)}, (0, 0, *FRAME), "frame"), frame
        for mark in self.marks:
            if mark.leader:
                start, end = mark.leader
                points = (*box(*start, 0, 0)[:2], *box(*end, 0, 0)[:2])
                leader = slide.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, *points)
                leader.name = f"Leader for {mark.key}"
                leader.line.color.rgb = _rgb("697F8D")
                leader.line.width = Pt(.7)
                leader.line.dash_style = MSO_LINE_DASH_STYLE.DASH
        for mark in self.marks:
            if mark.style == "route":
                shape = _freeform(slide, box, mark)
            elif mark.style == "table":
                shape = _grid(slide, box, mark, scale)
            else:
                shape = _shape(slide, box, mark, scale)
            yield mark, shape


def _shape(slide, box, mark, scale):
    style = mark.style
    if style in COLORS:
        shape_type = {"tag": MSO_SHAPE.PENTAGON, "state": MSO_SHAPE.ROUNDED_RECTANGLE,
                      "parallel": MSO_SHAPE.ROUNDED_RECTANGLE}.get(style, MSO_SHAPE.OVAL)
        shape = slide.shapes.add_shape(shape_type, *box(*mark.rect))
        shape.fill.solid()
        shape.fill.fore_color.rgb = _rgb(COLORS[style])
        shape.line.color.rgb = _rgb("37586F")
    else:
        shape = slide.shapes.add_textbox(*box(*mark.rect))
        shape.text_frame.margin_left = _px(3)
        shape.text_frame.margin_right = _px(2)
    shape.rotation = mark.observation.get("values", {}).get("rotation", 0)
    _set_text(shape.text_frame, mark.caption, (14 if style in COLORS else 11)*scale,
              bold=style in COLORS and style != "tag")
    if mark.leader:
        # Keep the text alongside its leader, including on a wide, wrapped caption.
        x, _, w, _ = mark.rect
        anchor = mark.leader[1][0]
        alignment = PP_ALIGN.RIGHT if anchor >= x+w-3 else PP_ALIGN.LEFT if anchor <= x+3 else PP_ALIGN.CENTER
        shape.text_frame.paragraphs[0].alignment = alignment
    return shape


def _freeform(slide, box, mark):
    x, y, w, h = mark.rect
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, *box(x, y, w, h))
    shape.fill.background()
    shape.line.color.rgb = _rgb("486980")
    shape.line.width = Pt(1.25)
    arrow = OxmlElement("a:tailEnd")
    arrow.set("type", "triangle")
    shape._element.spPr.ln.append(arrow)
    custom = OxmlElement("a:custGeom")
    listing = OxmlElement("a:pathLst")
    path = OxmlElement("a:path")
    path.set("w", str(_px(w)))
    path.set("h", str(_px(h)))
    path.set("fill", "none")
    listing.append(path)
    custom.append(listing)
    prop = shape._element.spPr
    prop.replace(prop.find(DRAW+"prstGeom"), custom)
    for operation, points in mark.geometry:
        command = OxmlElement(f"a:{operation}")
        for point in points.values():
            px, py = _xy(point)
            vertex = OxmlElement("a:pt")
            vertex.set("x", str(_px(px-x)))
            vertex.set("y", str(_px(py-y)))
            command.append(vertex)
        path.append(command)
    return shape


def _grid(slide, box, mark, scale):
    values = mark.observation["values"]
    keys, widths = values["row_order"], values["column_widths"]
    graphic = slide.shapes.add_table(len(keys), len(widths), *box(*mark.rect))
    table = graphic.table
    table.first_row = False
    for column, width in zip(table.columns, widths):
        column.width = _px(width*scale)
    for row, key in enumerate(keys):
        table.rows[row].height = _px(values["row_heights"][key]*scale)
        for column, data in enumerate(mark.geometry[key]):
            cell = table.cell(row, column)
            cell.margin_left = _px(5*scale)
            cell.margin_right = _px(4*scale)
            cell.margin_top = _px(2*scale)
            cell.margin_bottom = _px(2*scale)
            cell.fill.solid()
            cell.fill.fore_color.rgb = _rgb("E6F1FB" if column == 0 else ("F0F6FA" if row % 2 else "FFFFFF"))
            _set_text(cell.text_frame, data, 11*scale, bold=column == 0)
    return graphic


def _write_tags(presentation, slide, shape, key, tags):
    element = OxmlElement("p:tagLst")
    for name, value in tags.items():
        entry = OxmlElement("p:tag")
        entry.set("name", name)
        entry.set("val", value)
        element.append(entry)
    part = Part(PackURI(f"/ppt/tags/{key}.xml"), CONTENT_TYPE.PML_TAGS, presentation.part.package,
                etree.tostring(element))
    rel_id = slide.part.relate_to(part, RELATIONSHIP_TYPE.TAGS)
    data = OxmlElement("p:custDataLst")
    tag = OxmlElement("p:tags")
    tag.set(RID, rel_id)
    data.append(tag)
    shape._element.find(f".//{P}nvPr").append(data)


@dataclass
class _State:
    key: str
    scope: tuple
    kind: str
    raw: dict
    origin: dict
    coordinate_axes: tuple
    bubble: _Sheet
    detail: _Sheet | None = None
    table: _Sheet | None = None

    @property
    def title(self):
        return " / ".join(self.scope)


@dataclass(frozen=True)
class PowerPointExport:
    """Package bytes, matching baseline, and renderer diagnostics."""

    data: bytes
    baseline: Baseline
    diagnostics: tuple[str, ...]


class _Chart:
    def __init__(self, chart):
        self.chart = chart
        self.title = _text(chart.get("name") or "Statechart")
        self.states = []
        self.by_id = defaultdict(list)
        self.by_scope = {}
        self.bubbles = []
        self.tables = []
        self.diagnostics = []
        self.pairs = {}
        self._index(chart, ())

    def _index(self, node, scope):
        children = list(_children(node))
        if not children and scope:
            return None
        bounds_authored = any(
            child.get("other_attributes") or any(DRAWING in t.get("other_attributes", {})
                                                for t in child.get("transition", []))
            for _, child in children
        )
        page_size = max(8, len(children)) if bounds_authored else 8
        pages = []
        ordinals = defaultdict(int)
        items = []
        for index, (kind, child) in enumerate(children):
            if index % page_size == 0:
                number = len(pages) + 1
                title = " · ".join((self.title, _text(" / ".join(scope) or "Overview")))
                sheet = _Sheet(f"B-{len(self.bubbles)+1:03}", "BUBBLE", title)
                pages.append(sheet)
                self.bubbles.append(sheet)
                if number > 1:
                    sheet.title += f" · {number}"
            ordinal = ordinals[kind]
            ordinals[kind] += 1
            state_id = child.get("id")
            path = (*scope, state_id or f"@{kind}:{ordinal}")
            within = index % page_size
            origin = _point(258+(within % 3)*244, 74+(within//3)*160)
            axes = []
            for axis in AXES:
                try:
                    value, _ = _coordinates(child.get("other_attributes", {}), axis)
                    if value is not MISSING:
                        origin[axis] = float(value)
                    axes.append(axis)
                except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                    self.diagnostics.append(f"{' / '.join(path)}: {exc}")
            state = _State(f"S{len(self.states)+1:04}", path, kind, child, origin, tuple(axes), pages[-1])
            self.states.append(state)
            self.by_scope[path] = state
            items.append(state)
            if state_id:
                self.by_id[state_id].append(state)
        if not pages:
            pages.append(_Sheet("B-001", "BUBBLE", f"{self.title} · Overview"))
            self.bubbles.extend(pages)
        for state in items:
            state.detail = self._index(state.raw, state.scope)
        return pages[0]

    def _target(self, state, target_id):
        candidates = self.by_id[target_id]
        if len(candidates) == 1:
            return candidates[0]
        self.diagnostics.append(f"{state.title}: target {target_id!r} is missing or ambiguous.")
        return None

    def _table_rows(self):
        for state in self.states:
            coordinates = []
            for axis in AXES:
                if axis not in state.coordinate_axes:
                    coordinates.append("")
                    continue
                authored, _ = _coordinates(state.raw.get("other_attributes", {}), axis)
                coordinates.append(str(state.origin[axis]) if authored is MISSING else _plain(authored))
            x, y = coordinates
            yield state.key, (state.key, _text(state.title), x, y, state.kind.title(), "", ""), state, None
            for ordinal, transition in enumerate(state.raw.get("transition", [])):
                row = f"T-{state.key}-{ordinal+1:03}"
                targets = transition.get("target") or []
                title = f"{_text(state.title)} · {ordinal+1}"
                yield row, (row, title, "", "", _event(transition), _text(transition.get("cond") or ""),
                            _text(", ".join(targets)) if targets else "Stays in source"), None, (state, ordinal, targets)
            for index, invocation in enumerate(state.raw.get("invoke", []), start=1):
                row = f"I-{state.key}-{index:03}"
                source = invocation.get("src") or invocation.get("srcexpr") or "(inline or host supplied)"
                yield row, (row, _text(state.title), "", "", "Invoke", "", _text(source)), None, None

    def tabular(self):
        entries = list(self._table_rows())
        saved, _ = _json_attr(self.chart, TABLE, {"version": 1, "tables": {}})
        transition_pages = []
        for offset in range(0, max(1, len(entries)), 12):
            batch = entries[offset:offset+12]
            page = len(self.tables)+1
            key = f"T-{page:03}"
            sheet = _Sheet(key, "TABULAR", f"{self.title} · Transition table {page}")
            self.tables.append(sheet)
            rows = {"ID": ("ID", "State / source", "X", "Y", "Event / kind", "Guard", "Target / invoke")}
            cells, captions = [], {}
            for row, values, state, branch in batch:
                rows[row] = values
                if state:
                    state.table = sheet
                    for axis in state.coordinate_axes:
                        column = AXES.index(axis)+2
                        cells.append({"row": row, "column": column, "axis": axis,
                                      "state": state.scope, "baseline": values[column]})
                if branch:
                    transition_pages.append((sheet, row, branch))
            cell_keys = {(cell["row"], cell["column"]) for cell in cells}
            for row, values in rows.items():
                captions[row] = {str(index): text for index, text in enumerate(values)
                                 if index and (row, index) not in cell_keys}
            default = {"origin": _point(0, 0), "column_widths": TABLE_WIDTHS, "row_order": list(rows),
                       "row_heights": {row: (34 if row == "ID" else 44) for row in rows}}
            values = default | saved["tables"].get(key, {})
            try:
                x, y = _xy(values["origin"])
                widths = [_number(w) for w in values["column_widths"]]
                heights = {name: _number(h) for name, h in values["row_heights"].items()}
                order = values["row_order"]
                if (len(widths) != len(TABLE_WIDTHS) or len(order) != len(rows) or set(order) != rows.keys()
                    or heights.keys() != rows.keys() or min(*widths, *heights.values()) <= 0):
                    raise ValueError("Saved table layout does not match the rendered rows and columns.")
                values = {"origin": _point(x, y), "row_order": order, "column_widths": widths, "row_heights": heights}
            except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                self.diagnostics.append(f"{key}: {exc}")
                values = default
                x, y = 0, 0
            table_rect = (x, y, sum(values["column_widths"]), sum(values["row_heights"].values()))
            sheet.marks.append(_Mark(f"GRID-{key}", "TABLE", {"table": key},
                {"kind": "table", "values": values, "coordinate_cells": cells, "captions": captions},
                table_rect, "table", geometry=rows))
        for sheet, row, (state, ordinal, targets) in transition_pages:
            for index, target_id in enumerate(targets):
                target = self._target(state, target_id)
                if target and target.table is not sheet:
                    self._pair("T", sheet, target.table, state, ordinal, index, target, row=row)

    def bubble(self):
        for state in self.states:
            for ordinal, transition in enumerate(state.raw.get("transition", [])):
                self._bubble_transition(state, ordinal, transition)
            for index, invocation in enumerate(state.raw.get("invoke", []), start=1):
                x, y = _xy(state.origin)
                source = invocation.get("src") or invocation.get("srcexpr") or "(inline or host supplied)"
                self._caption(state.bubble, f"INVOKE-{state.key}-{index}", {"state": state.scope, "invoke": index},
                              f"Invoke · {_text(source)}", _point(x, y+STATE_SIZE[1]+19+20*index))
        for state in self.states:
            state.bubble.marks.append(_Mark(state.key, "STATE", {"state": state.scope},
                _observation("state", state.origin, STATE_SIZE, _text(state.scope[-1]),
                             axes=list(state.coordinate_axes)),
                (*_xy(state.origin), *STATE_SIZE), state.kind, _text(state.scope[-1]), link=state.detail))
        for sheet in self.bubbles:
            _place_local_captions(sheet)

    def _caption(self, sheet, key, host, label, origin, *, seed=None, auto_caption=False):
        size = (220, 22)
        kind = "label" if seed else "caption"
        observation = _observation(kind, origin, size, label)
        if seed:
            observation["seed"] = seed
        sheet.marks.append(_Mark(key, "LABEL", host, observation, (*_xy(origin), *size), "text", label,
                                 auto_caption=auto_caption))

    def _bubble_transition(self, state, ordinal, transition):
        targets = transition.get("target") or []
        if not targets:
            x, y = _xy(state.origin)
            self._caption(state.bubble, f"STAY-{state.key}-{ordinal}", {"state": state.scope, "transition": ordinal},
                          f"{_event(transition)} · stays", _point(x, y+STATE_SIZE[1]+ordinal*18))
            return
        try:
            drawing, _ = _json_attr(transition, DRAWING, {"version": 1, "branches": []})
            authored = {branch["target"]: branch for branch in drawing["branches"]}
            if len(authored) != len(drawing["branches"]):
                raise ValueError("Duplicate authored drawing branch.")
        except (ValueError, TypeError, KeyError) as exc:
            self.diagnostics.append(f"{state.title}, transition {ordinal+1}: {exc}")
            authored = {}
        for index, target_id in enumerate(targets):
            target = self._target(state, target_id)
            if target is None:
                x, y = _xy(state.origin)
                self._caption(state.bubble, f"MISSING-{state.key}-{ordinal}-{index}", {"state": state.scope},
                              f"{_event(transition)} → {_text(target_id)}", _point(x, y+STATE_SIZE[1]+ordinal*18))
                continue
            branch = authored.get(target_id, {})
            host = {"source": state.scope, "transition": ordinal, "target": index, "target_id": target_id}
            editable = targets.count(target_id) == 1
            start, end = _state_anchors(state, target)
            label = _event(transition)
            if transition.get("cond"):
                label += f" [{_text(transition['cond'])}]"
            source_sheet, dest_sheet = _sheet_owner(state), _sheet_owner(target)
            if state.bubble is target.bubble:
                sheets = {"local": source_sheet}
                if state is target:
                    x, y = _xy(state.origin)
                    path = _route(_point(x+132, y), _point(x+72, y),
                                  _point(x+184, y-86), _point(x+20, y-86))
                else:
                    path = _route(start, end)
                self._branch_part(state.bubble, host | {"direction": "local"}, sheets,
                                  branch.get("local", {}), path, label, editable)
            else:
                sheets = {"outgoing": source_sheet, "incoming": dest_sheet}
                marks = self._pair("B", state.bubble, target.bubble, state, ordinal, index, target,
                                   branch=branch, sheets=sheets, editable=editable)
                out_tag, in_tag = (mark.geometry for mark in marks)
                x, y = _xy(state.origin)
                px, py = _xy(target.origin)
                out_x, out_y = _tag_anchor(out_tag, tip=False)
                in_x, in_y = _tag_anchor(in_tag, tip=True)
                self._branch_part(state.bubble, host | {"direction": "outgoing"}, sheets,
                    branch.get("outgoing", {}), _route(_point(x+STATE_SIZE[0], y+32), _point(out_x, out_y)),
                    label, editable)
                self._branch_part(target.bubble, host | {"direction": "incoming"}, sheets,
                    branch.get("incoming", {}), _route(_point(in_x, in_y), _point(px, py+32)), "", editable)

    def _branch_part(self, sheet, host, sheets, authored, fallback, label, editable):
        direction = host["direction"]
        seed = {"sheets": sheets}
        path = authored.get("path", fallback)
        try:
            if authored and authored["sheet"] != sheets[direction]:
                raise ValueError("The authored drawing uses another sheet.")
            commands = _commands(path)
        except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
            self.diagnostics.append(f"{host['source']}, transition {host['transition']+1}: {exc}")
            path = fallback
            commands = _commands(fallback)
            editable = False
        points = [_xy(point) for _, coords in commands for point in coords.values()]
        left, top = (min(axis) for axis in zip(*points))
        right, bottom = (max(axis) for axis in zip(*points))
        key = f"{sheet.key}-{self.by_scope[host['source']].key}-{host['transition']}-{host['target']}-{direction.upper()}"
        observation = {}
        if editable:
            coordinates = {}
            for i, (_, coords) in enumerate(commands):
                for name, point in coords.items():
                    prefix = f"{i-1}.{name}" if i else name
                    coordinates.update({f"{prefix}.{axis}": _number(point[axis]) for axis in AXES})
            observation = {"kind": "route", "values": {"commands": [kind for kind, _ in commands],
                                                      "points": coordinates},
                           "seed": seed | {"geometry": path}}
        sheet.marks.insert(0, _Mark(f"ROUTE-{key}", "ROUTE", host, observation,
                                   (left, top, max(right-left, 1), max(bottom-top, 1)), "route", geometry=commands))
        if label:
            origin = authored.get("label", _point((left+right)/2-45, top-24))
            try:
                _xy(origin)
            except (KeyError, TypeError, ValueError, ArithmeticError) as exc:
                self.diagnostics.append(f"{key}: {exc}")
                origin = _point((left+right)/2-45, top-24)
                editable = False
            self._caption(sheet, f"LABEL-{key}", host, label, origin,
                          auto_caption=direction == "local" and "label" not in authored,
                          seed=seed | {"geometry": origin} if editable and direction == "outgoing" else None)

    def _pair(self, view, leaving, arriving, source, ordinal, index, target, *,
              row=None, branch=None, sheets=None, editable=False):
        pair = f"PAIR-{view}-{source.key}-{ordinal}-{index}"
        keys = (f"OUT-{pair}", f"IN-{pair}")
        self.pairs[pair] = list(keys)
        shapes = []
        host = {"source": source.scope, "transition": ordinal, "target": index, "target_id": target.raw["id"]}
        for direction, sheet, peer, label, style, tag_key in (
            ("outgoing", leaving, arriving, f"To {target.scope[-1]}", "OUTPUT", keys[0]),
            ("incoming", arriving, leaving, f"From {source.scope[-1]}", "INPUT", keys[1]),
        ):
            count = sheet.tag_counts[direction]
            sheet.tag_counts[direction] += 1
            width, height = TAG_SIZE
            lane, slot = divmod(count, 16)
            if view == "T":
                table = sheet.marks[0].rect
                column = 2*lane + (direction == "incoming")
                x = table[0] + table[2] + 20 + column*(width+8)
                y = table[1] + slot*(height+5)
                label = f"{row} · {label}"
            else:
                x = (FRAME[0] - width + lane*(width+8)) if direction == "outgoing" else -lane*(width+8)
                y = 20 + slot*(height+6)
            geometry = {"origin": _point(x, y), "width": width, "height": height, "rotation": 0}
            can_edit = editable
            authored = (branch or {}).get(direction, {})
            if "tag" in authored:
                try:
                    saved = authored["tag"]
                    if authored["sheet"] != sheets[direction]:
                        raise ValueError("The authored tag uses another sheet.")
                    x, y = _xy(saved["origin"])
                    width, height, rotation = (_number(saved[key]) for key in ("width", "height", "rotation"))
                    if min(width, height) <= 0 or not 0 <= rotation < 360:
                        raise ValueError("Invalid tag dimensions or rotation.")
                    geometry = {"origin": _point(x, y), "width": width, "height": height, "rotation": rotation}
                except (ValueError, TypeError, KeyError, ArithmeticError) as exc:
                    self.diagnostics.append(f"{tag_key}: {exc}")
                    can_edit = False
            # Re-read usable geometry after an optional authored override.
            x, y = _xy(geometry["origin"])
            width, height = geometry["width"], geometry["height"]
            label = _text(label)
            observation = _observation("tag" if can_edit else "caption", geometry["origin"],
                                       (width, height), label, rotation=geometry["rotation"])
            if can_edit:
                observation["seed"] = {"sheets": sheets, "geometry": geometry}
            mark = _Mark(tag_key, style, host | {"direction": direction}, observation,
                         (x, y, width, height), "tag", label, geometry, peer, pair)
            sheet.marks.append(mark)
            shapes.append(mark)
        return shapes


def _event(transition):
    return _text(transition.get("event") or "(automatic)")


def _observation(kind, origin, size, caption, **extra):
    return {"kind": kind, "values": {"origin": origin, "size": list(size), "caption": caption, **extra}}


def _sheet_owner(state):
    return state.scope[-2] if len(state.scope) > 1 else None


def _state_anchors(source, target):
    sx, sy = _xy(source.origin)
    tx, ty = _xy(target.origin)
    width, height = STATE_SIZE
    if abs(sx-tx) > abs(sy-ty):
        return (_point(sx+(width if tx > sx else 0), sy+height/2),
                _point(tx+(0 if tx > sx else width), ty+height/2))
    return (_point(sx+width/2, sy+(height if ty > sy else 0)),
            _point(tx+width/2, ty+(0 if ty > sy else height)))


def _tag_anchor(tag, *, tip):
    from math import cos, radians, sin

    x, y = _xy(tag["origin"])
    radius = tag["width"]/2
    angle = radians(tag["rotation"])
    factor = 1 if tip else -1
    return x+radius+factor*radius*cos(angle), y+tag["height"]/2+factor*radius*sin(angle)


def export_pptx(payload: bytes, *, view: str) -> PowerPointExport:
    """Render a validated chart while retaining the exact input SCJSON bytes.

    :param payload: Canonical SCJSON, encoded as UTF-8.
    :param view: tabular, bubble, or both.
    :return: PowerPoint bytes with the attached portable baseline and renderer diagnostics.
    """
    if view not in VIEWS:
        raise ValueError("Choose tabular, bubble, or both.")
    if len(payload) > MAX_EXPANDED:
        raise PackageError("baseline-size")
    chart = _json_object(payload)
    validate_executable_keys(chart)
    Scxml.model_validate(chart)
    plan = _Chart(chart)
    if view != "bubble":
        plan.tabular()
    if view != "tabular":
        plan.bubble()
    sheets = [*plan.tables, *(plan.bubbles if view != "tabular" else [])]
    deck = Presentation()
    deck.slide_width, deck.slide_height = map(_px, PAGE)
    slides = {}
    for sheet in sheets:
        slide = deck.slides.add_slide(deck.slide_layouts[6])
        slide.name = sheet.key
        slides[sheet.key] = slide
    chart_id = "CHART"
    objects, observations, shapes = {}, {}, []
    for sheet in sheets:
        slide = slides[sheet.key]
        for mark, shape in sheet.draw(slide):
            if mark.key in objects:
                raise ValueError(f"Duplicate rendered object {mark.key}.")
            shape.name = mark.key
            objects[mark.key] = {"chart": chart_id, "view": sheet.view, "sheet": sheet.key,
                                 "role": mark.role, "host": mark.host}
            if mark.pair:
                objects[mark.key]["pair"] = mark.pair
            if mark.observation:
                observations[mark.key] = mark.observation
            if mark.link:
                shape.click_action.target_slide = slides[mark.link.key]
            shapes.append((slide, shape, mark.key))
    baseline = Baseline(_json({"version": 1, "instance": str(uuid4()).upper(), "scope": "complete",
        "views": list(VIEWS[view]), "roots": [chart_id], "charts": [{"id": chart_id, "encoding": "base64",
        "scjson": b64encode(payload).decode("ascii"), "digest": _digest(payload)}], "objects": objects,
        "pairs": plan.pairs, "positions": {"observations": observations}}).encode())
    for slide, shape, key in shapes:
        _write_tags(deck, slide, shape, key, baseline.object_tags(key))
    raw = BytesIO()
    deck.save(raw)
    return PowerPointExport(embed_baseline(raw.getvalue(), baseline), baseline, tuple(dict.fromkeys(plan.diagnostics)))
