//! Agent Name: rust-pptx-render
//!
//! Part of the scjson project.
//! Developed by Softoboros Technology Inc.
//! Licensed under the BSD 1-Clause License.
//!
//! Plan an editable statechart and emit native PresentationML objects.

use super::package::{
    self, digest, encode, fail, io, Baseline, Chart, Manifest, Object, Result, A, DS, MAX_ENTRIES,
    MAX_EXPANDED, MAX_FILE, NS, P, PK, R,
};
use super::View;
use serde_json::{json, Value};
use std::collections::{BTreeMap, BTreeSet};
use std::fmt::Write as _;
use std::io::{Cursor, Write};
use uuid::Uuid;
use zip::{write::FileOptions, CompressionMethod, ZipWriter};

const PAGE: [f64; 2] = [1280.0, 720.0];
const FRAME: [f64; 2] = [1168.0, 606.0];
const STATE: [f64; 2] = [178.0, 64.0];
const WIDTHS: [f64; 7] = [76.0, 186.0, 68.0, 68.0, 135.0, 158.0, 181.0];
pub(super) const KINDS: [&str; 4] = ["state", "parallel", "final", "history"];
pub(super) const EMU: f64 = 9525.0;
const MAIN_TYPE: &str = "application/vnd.openxmlformats-officedocument.presentationml";
const DRAW_TYPE: &str = "application/vnd.openxmlformats-officedocument.drawingml";
const TABLE_URI: &str = "http://schemas.openxmlformats.org/drawingml/2006/table";
const TYPES: &str = "http://schemas.openxmlformats.org/package/2006/content-types";

pub(super) fn array(value: &Value) -> &[Value] {
    value.as_array().map(Vec::as_slice).unwrap_or_default()
}
pub(super) fn number(value: &Value) -> Option<f64> {
    let parsed = value
        .as_f64()
        .or_else(|| value.as_str()?.trim().parse().ok())?;
    (parsed.is_finite() && parsed.abs() < 1e10).then_some(parsed)
}
pub(super) fn point(value: &Value) -> Option<[f64; 2]> {
    Some([number(&value["x"])?, number(&value["y"])?])
}
pub(super) fn xy([x, y]: [f64; 2]) -> Value {
    json!({"x": x, "y": y})
}
pub(super) fn metadata(value: &Value) -> Option<Value> {
    if value.is_object() {
        Some(value.clone())
    } else {
        serde_json::from_str(value.as_str()?).ok()
    }
}
pub(super) fn aliases(axis: &str) -> [&'static str; 5] {
    if axis == "x" {
        ["position_x", "POSITION_X", "positionX", "pos_x", "posX"]
    } else {
        ["position_y", "POSITION_Y", "positionY", "pos_y", "posY"]
    }
}
pub(super) fn coords(attrs: &Value, axis: &str) -> Result<Option<(f64, String)>> {
    let mut values = Vec::new();
    for key in aliases(axis) {
        if let Some(value) = attrs.get(key) {
            values.push((
                number(value).ok_or_else(|| format!("Invalid {key}"))?,
                value
                    .as_str()
                    .map(str::to_owned)
                    .unwrap_or_else(|| value.to_string()),
            ));
        }
    }
    if let Some(value) = attrs.get("position") {
        if value.is_object() {
            let position = value.get(axis).ok_or("Invalid position extension")?;
            values.push((
                number(position).ok_or("Invalid position extension")?,
                position
                    .as_str()
                    .map(str::to_owned)
                    .unwrap_or_else(|| position.to_string()),
            ));
        } else {
            let (x, y) = value
                .as_str()
                .and_then(|entry| entry.split_once(','))
                .ok_or("Invalid position extension")?;
            let lexeme = if axis == "x" { x } else { y }.trim().to_owned();
            values.push((
                number(&json!(lexeme)).ok_or("Invalid position extension")?,
                lexeme,
            ));
        }
    }
    if values.windows(2).any(|pair| pair[0].0 != pair[1].0) {
        return fail("invalid-position", "Conflicting state position aliases.");
    }
    Ok(values.into_iter().next())
}
fn text(value: &str) -> String {
    value.split_whitespace().collect::<Vec<_>>().join(" ")
}
fn escape(value: &str) -> String {
    let mut escaped = String::new();
    for char in value.chars() {
        match char {
            '&' => escaped.push_str("&amp;"),
            '<' => escaped.push_str("&lt;"),
            '>' => escaped.push_str("&gt;"),
            '"' => escaped.push_str("&quot;"),
            '\'' => escaped.push_str("&apos;"),
            '\t' | '\n' | '\r' => escaped.push(char),
            value if !value.is_control() && value != '\u{fffe}' && value != '\u{ffff}' => {
                escaped.push(value)
            }
            _ => {}
        }
    }
    escaped
}
fn emu(value: f64) -> i64 {
    (value * EMU).round() as i64
}
fn uuid() -> String {
    Uuid::new_v4().to_string().to_ascii_uppercase()
}

#[derive(Clone)]
struct State<'a> {
    key: String,
    path: Vec<String>,
    kind: &'static str,
    raw: &'a Value,
    origin: [f64; 2],
    coordinates: [Option<String>; 2],
    editable: Vec<&'static str>,
    sheet: usize,
    detail: Option<usize>,
}
impl State<'_> {
    fn label(&self) -> &str {
        self.path.last().map_or("", String::as_str)
    }
    fn parent(&self) -> Value {
        self.path
            .len()
            .checked_sub(2)
            .map_or(Value::Null, |index| json!(self.path[index]))
    }
}

struct Sheet {
    id: String,
    view: &'static str,
    title: String,
    marks: Vec<Mark>,
}
impl Sheet {
    fn new(id: String, view: &'static str, title: String) -> Self {
        let frame = Mark::shape(
            format!("FRAME-{id}"),
            "FRAME",
            json!({"frame":id}),
            json!({"kind":"frame","dimensions":FRAME}),
            [0.0, 0.0, FRAME[0], FRAME[1]],
            "",
            None,
        );
        Self {
            id,
            view,
            title,
            marks: vec![frame],
        }
    }
}
struct Mark {
    key: String,
    role: &'static str,
    host: Value,
    observation: Value,
    bounds: [f64; 4],
    native: Native,
    link: Option<usize>,
    pair: Option<String>,
}
enum Native {
    Shape {
        caption: String,
        fill: Option<&'static str>,
        rotation: f64,
    },
    Table {
        rows: Vec<Vec<String>>,
        widths: Vec<f64>,
        heights: Vec<f64>,
    },
    Route(Vec<(&'static str, Vec<[f64; 2]>)>),
}
impl Mark {
    fn shape(
        key: String,
        role: &'static str,
        host: Value,
        observation: Value,
        bounds: [f64; 4],
        caption: &str,
        fill: Option<&'static str>,
    ) -> Self {
        Self {
            key,
            role,
            host,
            observation,
            bounds,
            native: Native::Shape {
                caption: caption.into(),
                fill,
                rotation: 0.0,
            },
            link: None,
            pair: None,
        }
    }
}
struct Plan<'a> {
    states: Vec<State<'a>>,
    sheets: Vec<Sheet>,
    pairs: BTreeMap<String, Vec<String>>,
    title: String,
    diagnostics: Vec<String>,
}

fn children(node: &Value) -> Result<Vec<(&'static str, usize, &Value)>> {
    let mut used = [0; 4];
    let mut children = Vec::new();
    for kind in array(
        node.get("state_order")
            .or_else(|| node.get("region_order"))
            .unwrap_or(&Value::Null),
    ) {
        let index = KINDS
            .iter()
            .position(|name| Some(*name) == kind.as_str())
            .ok_or("invalid state_order")?;
        let ordinal = used[index];
        used[index] += 1;
        children.push((
            KINDS[index],
            ordinal,
            array(&node[KINDS[index]])
                .get(ordinal)
                .ok_or("invalid state_order")?,
        ));
    }
    for (i, kind) in KINDS.iter().enumerate() {
        for (ordinal, child) in array(&node[kind]).iter().enumerate().skip(used[i]) {
            children.push((kind, ordinal, child));
        }
    }
    Ok(children)
}
impl<'a> Plan<'a> {
    fn index(&mut self, root: &'a Value, path: &[String]) -> Result<Option<usize>> {
        let children = children(root)?;
        if children.is_empty() && !path.is_empty() {
            return Ok(None);
        }
        let initial = self.sheets.len();
        let authored = children.iter().any(|(_, _, child)| {
            child["other_attributes"]
                .as_object()
                .is_some_and(|attrs| !attrs.is_empty())
                || array(&child["transition"]).iter().any(|branch| {
                    branch["other_attributes"]
                        .get("transition_drawing")
                        .is_some()
                })
        });
        let page_size = if authored { children.len().max(8) } else { 8 };
        let chapter = if path.is_empty() {
            "Overview".into()
        } else {
            path.join(" / ")
        };
        let mut indexed = Vec::new();
        for page in 0..children.len().max(1).div_ceil(page_size) {
            let sheet = self.sheets.len();
            self.sheets.push(Sheet::new(
                format!("B-{:03}", sheet + 1),
                "BUBBLE",
                format!("{} · {chapter}", self.title),
            ));
            for (within, &(kind, ordinal, raw)) in children
                .iter()
                .skip(page * page_size)
                .take(page_size)
                .enumerate()
            {
                let mut scope = path.to_owned();
                scope.push(
                    raw["id"]
                        .as_str()
                        .map(str::to_owned)
                        .unwrap_or_else(|| format!("@{kind}:{ordinal}")),
                );
                let mut origin = [
                    258.0 + (within % 3) as f64 * 244.0,
                    74.0 + (within / 3) as f64 * 160.0,
                ];
                let mut coordinates = [None, None];
                let mut editable = Vec::new();
                for (index, axis) in ["x", "y"].into_iter().enumerate() {
                    match coords(&raw["other_attributes"], axis) {
                        Ok(saved) => {
                            editable.push(axis);
                            if let Some((number, lexeme)) = saved {
                                origin[index] = number;
                                coordinates[index] = Some(lexeme);
                            }
                        }
                        Err(error) => self
                            .diagnostics
                            .push(format!("{}: {error}", scope.join(" / "))),
                    }
                }
                let index = self.states.len();
                self.states.push(State {
                    key: format!("S{:04}", index + 1),
                    path: scope,
                    kind,
                    raw,
                    origin,
                    coordinates,
                    editable,
                    sheet,
                    detail: None,
                });
                indexed.push(index);
            }
        }
        for index in indexed {
            let state = self.states[index].clone();
            self.states[index].detail = self.index(state.raw, &state.path)?;
        }
        Ok(Some(initial))
    }

    fn target(&mut self, id: &str) -> Option<usize> {
        let matches: Vec<_> = self
            .states
            .iter()
            .enumerate()
            .filter(|(_, state)| state.raw["id"].as_str() == Some(id))
            .map(|(index, _)| index)
            .collect();
        match matches.as_slice() {
            [index] => Some(*index),
            _ => {
                self.diagnostics
                    .push(format!("Missing or ambiguous transition target {id}."));
                None
            }
        }
    }

    fn add_tag(&mut self, endpoint: TagEnd<'_>, host: &Value, pair: &str, sheets: &Value) -> Value {
        let TagEnd {
            sheet,
            peer,
            label,
            role,
            authored,
            direction,
            editable,
        } = endpoint;
        let lower = direction == "incoming";
        let attachments = self.sheets[sheet]
            .marks
            .iter()
            .filter(|mark| mark.role == role)
            .count();
        let x = if self.sheets[sheet].view == "TABULAR" {
            880.0 + if lower { 145.0 } else { 0.0 }
        } else if lower {
            10.0 + (attachments / 16) as f64 * -148.0
        } else {
            1010.0 + (attachments / 16) as f64 * 148.0
        };
        let y = 20.0 + (attachments % 16) as f64 * 36.0;
        let [x, y] = point(&authored["origin"]).unwrap_or([x, y]);
        let width = number(&authored["width"])
            .filter(|n| *n > 0.0)
            .unwrap_or(142.0);
        let height = number(&authored["height"])
            .filter(|n| *n > 0.0)
            .unwrap_or(30.0);
        let rotation = number(&authored["rotation"]).unwrap_or_default();
        let geometry =
            json!({"origin":{"x":x,"y":y},"width":width,"height":height,"rotation":rotation});
        let mut observation = observation(
            if editable { "tag" } else { "caption" },
            [x, y],
            [width, height],
            label,
        );
        observation["values"]["rotation"] = json!(rotation);
        if editable {
            observation["seed"] = json!({"sheets": sheets, "geometry": geometry});
        }
        let mut host = host.clone();
        host["direction"] = json!(direction);
        let key = format!("{role}-{pair}");
        let mut mark = Mark::shape(
            key,
            role,
            host,
            observation,
            [x, y, width, height],
            label,
            Some("E6F1FB"),
        );
        if let Native::Shape {
            rotation: target, ..
        } = &mut mark.native
        {
            *target = rotation;
        }
        mark.pair = Some(pair.into());
        mark.link = Some(peer);
        self.sheets[sheet].marks.push(mark);
        geometry
    }

    fn pair(&mut self, request: Pair<'_>) -> [Value; 2] {
        let Pair {
            start,
            end,
            key,
            host,
            branch,
            sheets,
            from,
            to,
            editable,
        } = request;
        let caption = format!("To {to}");
        let out = self.add_tag(
            TagEnd {
                sheet: start,
                peer: end,
                label: &caption,
                role: "OUTPUT",
                direction: "outgoing",
                authored: &branch["outgoing"]["tag"],
                editable,
            },
            host,
            key,
            sheets,
        );
        let caption = format!("From {from}");
        let incoming = self.add_tag(
            TagEnd {
                sheet: end,
                peer: start,
                label: &caption,
                role: "INPUT",
                direction: "incoming",
                authored: &branch["incoming"]["tag"],
                editable,
            },
            host,
            key,
            sheets,
        );
        self.pairs.insert(
            key.into(),
            vec![format!("OUTPUT-{key}"), format!("INPUT-{key}")],
        );
        [out, incoming]
    }

    fn tables(&mut self, root: &Value) -> Result<()> {
        let mut entries = Vec::new();
        for (index, state) in self.states.iter().enumerate() {
            let description = text(&state.path.join(" / "));
            let cells = vec![
                state.key.clone(),
                description.clone(),
                state.coordinates[0]
                    .clone()
                    .unwrap_or_else(|| state.origin[0].to_string()),
                state.coordinates[1]
                    .clone()
                    .unwrap_or_else(|| state.origin[1].to_string()),
                state.kind.into(),
                String::new(),
                String::new(),
            ];
            entries.push(Row {
                cells,
                state: Some(index),
                transition: None,
            });
            for (ordinal, branch) in array(&state.raw["transition"]).iter().enumerate() {
                let targets = array(&branch["target"]);
                let destination = if targets.is_empty() {
                    "Stays in source".into()
                } else {
                    targets
                        .iter()
                        .filter_map(Value::as_str)
                        .collect::<Vec<_>>()
                        .join(", ")
                };
                entries.push(Row {
                    cells: vec![
                        format!("T-{}-{:03}", state.key, ordinal + 1),
                        format!("{description} · {}", ordinal + 1),
                        "".into(),
                        "".into(),
                        event(branch),
                        text(branch["cond"].as_str().unwrap_or_default()),
                        destination,
                    ],
                    state: None,
                    transition: Some((index, ordinal)),
                });
            }
            for (ordinal, invocation) in array(&state.raw["invoke"]).iter().enumerate() {
                let source = invocation["src"]
                    .as_str()
                    .or_else(|| invocation["srcexpr"].as_str())
                    .unwrap_or("(inline or host supplied)");
                entries.push(Row {
                    cells: vec![
                        format!("I-{}-{:03}", state.key, ordinal + 1),
                        description.clone(),
                        "".into(),
                        "".into(),
                        "Invoke".into(),
                        "".into(),
                        text(source),
                    ],
                    state: None,
                    transition: None,
                });
            }
        }
        let layout =
            metadata(&root["other_attributes"]["pptx_table_layout"]).unwrap_or(Value::Null);
        let mut placements = BTreeMap::new();
        let mut transitions = Vec::new();
        for page in 0..entries.len().max(1).div_ceil(12) {
            let sheet = self.sheets.len();
            let label = format!("T-{:03}", page + 1);
            let mut rows = vec![[
                "ID",
                "State / source",
                "X",
                "Y",
                "Event / kind",
                "Guard",
                "Target / invoke",
            ]
            .map(str::to_owned)
            .to_vec()];
            let mut coordinate_cells = Vec::new();
            let mut captions = BTreeMap::new();
            for row in entries.iter().skip(page * 12).take(12) {
                let cells = row.cells.clone();
                let mut variable = BTreeSet::new();
                if let Some(index) = row.state {
                    let state = &self.states[index];
                    placements.insert(index, sheet);
                    for (column, axis) in [(2, "x"), (3, "y")] {
                        if state.editable.contains(&axis) {
                            coordinate_cells.push(json!({"row": cells[0],"column":column,"axis":axis,"state":state.path,"baseline":cells[column]}));
                            variable.insert(column);
                        }
                    }
                }
                if let Some((index, ordinal)) = row.transition {
                    transitions.push((sheet, index, ordinal));
                }
                let fixed: BTreeMap<_, _> = cells
                    .iter()
                    .enumerate()
                    .skip(1)
                    .filter(|(index, _)| !variable.contains(index))
                    .map(|(index, value)| (index.to_string(), value.clone()))
                    .collect();
                captions.insert(cells[0].clone(), fixed);
                rows.push(cells);
            }
            let stored = &layout["tables"][&label];
            let ids: BTreeSet<_> = rows.iter().map(|row| row[0].clone()).collect();
            if let Some(order) = stored["row_order"].as_array() {
                let recorded = order
                    .iter()
                    .filter_map(Value::as_str)
                    .map(str::to_owned)
                    .collect::<BTreeSet<_>>();
                if recorded == ids && order.len() == ids.len() {
                    let rank: BTreeMap<_, _> = order
                        .iter()
                        .enumerate()
                        .filter_map(|(i, key)| key.as_str().map(|key| (key, i)))
                        .collect();
                    rows.sort_by_key(|row| rank[row[0].as_str()]);
                }
            }
            let widths: Vec<_> = match stored["column_widths"].as_array() {
                Some(items)
                    if items.len() == WIDTHS.len()
                        && items
                            .iter()
                            .all(|item| number(item).is_some_and(|n| n > 0.0)) =>
                {
                    items.iter().filter_map(number).collect()
                }
                _ => WIDTHS.into(),
            };
            let heights: Vec<_> = rows
                .iter()
                .map(|row| {
                    number(&stored["row_heights"][&row[0]])
                        .filter(|n| *n > 0.0)
                        .unwrap_or(if row[0] == "ID" { 34.0 } else { 44.0 })
                })
                .collect();
            let [x, y] = point(&stored["origin"]).unwrap_or([0.0, 0.0]);
            let observed = json!({"kind":"table","values":{
                "origin":{"x":x,"y":y},"column_widths":widths,"row_order":rows.iter().map(|row| &row[0]).collect::<Vec<_>>(),
                "row_heights":rows.iter().zip(&heights).map(|(row,height)| (row[0].clone(), height)).collect::<BTreeMap<_,_>>()
            }, "coordinate_cells":coordinate_cells,"captions":captions});
            let mark = Mark {
                key: format!("GRID-{label}"),
                role: "TABLE",
                host: json!({"table":label}),
                observation: observed,
                bounds: [x, y, widths.iter().sum(), heights.iter().sum()],
                native: Native::Table {
                    rows,
                    widths,
                    heights,
                },
                link: None,
                pair: None,
            };
            let mut page = Sheet::new(
                label,
                "TABULAR",
                format!("{} · Transition table {}", self.title, page + 1),
            );
            page.marks.push(mark);
            self.sheets.push(page);
        }
        for (start, index, ordinal) in transitions {
            let state = self.states[index].clone();
            for (branch_index, id) in array(&state.raw["transition"][ordinal]["target"])
                .iter()
                .enumerate()
            {
                let Some(id) = id.as_str() else {
                    continue;
                };
                let Some(target) = self.target(id) else {
                    continue;
                };
                let end = placements[&target];
                if start != end {
                    let destination = self.states[target].clone();
                    let host = json!({"source":state.path,"transition":ordinal,"target":branch_index,"target_id":id});
                    self.pair(Pair {
                        start,
                        end,
                        key: &format!("P-T-{}-{ordinal}-{branch_index}", state.key),
                        host: &host,
                        branch: &Value::Null,
                        sheets: &Value::Null,
                        from: state.label(),
                        to: destination.label(),
                        editable: false,
                    });
                }
            }
        }
        Ok(())
    }

    fn bubbles(&mut self) -> Result<()> {
        for index in 0..self.states.len() {
            let state = self.states[index].clone();
            for (ordinal, branch) in array(&state.raw["transition"]).iter().enumerate() {
                let targets = array(&branch["target"]);
                let [x, y] = state.origin;
                if targets.is_empty() {
                    let caption = format!("{} · stays", event(branch));
                    let origin = [x, y + STATE[1] + ordinal as f64 * 18.0];
                    self.sheets[state.sheet].marks.push(caption_mark(
                        format!("STAY-{}-{ordinal}", state.key),
                        &caption,
                        origin,
                        json!({"state":state.path,"transition":ordinal}),
                        None,
                    ));
                    continue;
                }
                let drawing = metadata(&branch["other_attributes"]["transition_drawing"])
                    .unwrap_or(Value::Null);
                for (branch_index, target) in targets.iter().enumerate() {
                    let Some(id) = target.as_str() else {
                        continue;
                    };
                    let Some(dest) = self.target(id) else {
                        continue;
                    };
                    let destination = self.states[dest].clone();
                    let [u, v] = destination.origin;
                    let fallback = json!({"from":"free","to":"free","start":xy([x+STATE[0],y+STATE[1]/2.0]),"segments":[{"kind":"line","end":xy([u,v+STATE[1]/2.0])}]});
                    let authored = array(&drawing["branches"])
                        .iter()
                        .find(|part| part["target"].as_str() == Some(id))
                        .unwrap_or(&Value::Null);
                    let host = json!({"source":state.path,"transition":ordinal,"target":branch_index,"target_id":id});
                    let label =
                        if let Some(guard) = branch["cond"].as_str().filter(|s| !s.is_empty()) {
                            format!("{} [{}]", event(branch), text(guard))
                        } else {
                            event(branch)
                        };
                    let key = format!("{}-{ordinal}-{branch_index}", state.key);
                    if state.sheet == destination.sheet {
                        let sheets = json!({"local":state.parent()});
                        let fallback = if index == dest {
                            json!({"from":"free","to":"free","start":xy([x+132.0,y]),"segments":[{"kind":"cubic","first":xy([x+184.0,y-86.0]),"second":xy([x+20.0,y-86.0]),"end":xy([x+72.0,y])}]})
                        } else {
                            fallback
                        };
                        let half = &authored["local"];
                        add_route(
                            &mut self.sheets[state.sheet],
                            &key,
                            "local",
                            &host,
                            &sheets,
                            half,
                            &fallback,
                            Some(&label),
                        )?;
                    } else {
                        let sheets =
                            json!({"outgoing":state.parent(),"incoming":destination.parent()});
                        let [out, incoming] = self.pair(Pair {
                            start: state.sheet,
                            end: destination.sheet,
                            key: &format!("P-B-{key}"),
                            host: &host,
                            branch: authored,
                            sheets: &sheets,
                            from: state.label(),
                            to: destination.label(),
                            editable: targets.iter().filter(|entry| *entry == target).count() == 1,
                        });
                        let fallback_out = json!({"from":"free","to":"free","start":fallback["start"],"segments":[{"kind":"line","end":xy(tag_anchor(&out,false))}]});
                        let fallback_in = json!({"from":"free","to":"free","start":xy(tag_anchor(&incoming,true)),"segments":[{"kind":"line","end":fallback["segments"][0]["end"]}]});
                        add_route(
                            &mut self.sheets[state.sheet],
                            &key,
                            "outgoing",
                            &host,
                            &sheets,
                            &authored["outgoing"],
                            &fallback_out,
                            Some(&label),
                        )?;
                        add_route(
                            &mut self.sheets[destination.sheet],
                            &key,
                            "incoming",
                            &host,
                            &sheets,
                            &authored["incoming"],
                            &fallback_in,
                            None,
                        )?;
                    }
                }
            }
            for (ordinal, invocation) in array(&state.raw["invoke"]).iter().enumerate() {
                let reference = invocation["src"]
                    .as_str()
                    .or_else(|| invocation["srcexpr"].as_str())
                    .unwrap_or("(inline or host supplied)");
                self.sheets[state.sheet].marks.push(caption_mark(
                    format!("INVOKE-{}-{ordinal}", state.key),
                    &format!("Invoke · {reference}"),
                    [
                        state.origin[0],
                        state.origin[1] + STATE[1] + 19.0 + ordinal as f64 * 20.0,
                    ],
                    json!({"state":state.path,"invoke":ordinal}),
                    None,
                ));
            }
        }
        for state in &self.states {
            let [x, y] = state.origin;
            let label = text(state.label());
            let mut observed = observation("state", [x, y], STATE, &label);
            observed["values"]["axes"] = json!(state.editable);
            let mut mark = Mark::shape(
                state.key.clone(),
                "STATE",
                json!({"state":state.path}),
                observed,
                [x, y, STATE[0], STATE[1]],
                &label,
                Some(if state.kind == "final" {
                    "DBE4F4"
                } else {
                    "D5E7F5"
                }),
            );
            mark.link = state.detail;
            self.sheets[state.sheet].marks.push(mark);
        }
        Ok(())
    }
}

struct Row {
    cells: Vec<String>,
    state: Option<usize>,
    transition: Option<(usize, usize)>,
}
struct TagEnd<'a> {
    sheet: usize,
    peer: usize,
    label: &'a str,
    role: &'static str,
    authored: &'a Value,
    direction: &'static str,
    editable: bool,
}
struct Pair<'a> {
    start: usize,
    end: usize,
    key: &'a str,
    host: &'a Value,
    branch: &'a Value,
    sheets: &'a Value,
    from: &'a str,
    to: &'a str,
    editable: bool,
}
fn observation(kind: &str, origin: [f64; 2], size: [f64; 2], caption: &str) -> Value {
    json!({"kind":kind,"values":{"origin":xy(origin),"size":size,"caption":caption}})
}
fn event(branch: &Value) -> String {
    text(
        branch["event"]
            .as_str()
            .filter(|value| !value.is_empty())
            .unwrap_or("(automatic)"),
    )
}
fn tag_anchor(tag: &Value, far_end: bool) -> [f64; 2] {
    let [x, y] = point(&tag["origin"]).unwrap_or_default();
    let width = number(&tag["width"]).unwrap_or(142.0);
    let height = number(&tag["height"]).unwrap_or(30.0);
    let theta = number(&tag["rotation"]).unwrap_or_default().to_radians();
    let direction = if far_end { 1.0 } else { -1.0 };
    [
        x + width / 2.0 + theta.cos() * width / 2.0 * direction,
        y + height / 2.0 + theta.sin() * width / 2.0 * direction,
    ]
}
fn caption_mark(
    key: String,
    value: &str,
    origin: [f64; 2],
    host: Value,
    seed: Option<Value>,
) -> Mark {
    let mut observed = observation(
        if seed.is_some() { "label" } else { "caption" },
        origin,
        [220.0, 22.0],
        value,
    );
    if let Some(seed) = seed {
        observed["seed"] = seed;
    }
    Mark::shape(
        key,
        "LABEL",
        host,
        observed,
        [origin[0], origin[1], 220.0, 22.0],
        value,
        None,
    )
}
fn add_route(
    sheet: &mut Sheet,
    key: &str,
    direction: &str,
    host: &Value,
    sheets: &Value,
    half: &Value,
    fallback: &Value,
    label: Option<&str>,
) -> Result<()> {
    let path = half.get("path").unwrap_or(fallback);
    let start = point(&path["start"]).ok_or("Invalid authored path start.")?;
    let mut operations = vec![("moveTo", vec![start])];
    let mut points = BTreeMap::from([("start.x".into(), start[0]), ("start.y".into(), start[1])]);
    let mut extent = [start[0], start[1], start[0], start[1]];
    for (index, segment) in array(&path["segments"]).iter().enumerate() {
        let (kind, names): (_, &[_]) = match segment["kind"].as_str() {
            Some("line") => ("lnTo", &["end"]),
            Some("cubic") => ("cubicBezTo", &["first", "second", "end"]),
            _ => return fail("invalid-route", "Unsupported authored route segment."),
        };
        let mut vertices = Vec::new();
        for name in names {
            let [x, y] = point(&segment[*name]).ok_or("Invalid authored path point.")?;
            points.insert(format!("{index}.{name}.x"), x);
            points.insert(format!("{index}.{name}.y"), y);
            extent = [
                extent[0].min(x),
                extent[1].min(y),
                extent[2].max(x),
                extent[3].max(y),
            ];
            vertices.push([x, y]);
        }
        operations.push((kind, vertices));
    }
    let [x0, y0, x1, y1] = extent;
    let mut host = host.clone();
    host["direction"] = json!(direction);
    let reference = direction.to_ascii_uppercase();
    let observed = json!({"kind":"route","values":{"commands":operations.iter().map(|entry|entry.0).collect::<Vec<_>>(),"points":points},
        "seed":{"sheets":sheets,"geometry":path}});
    sheet.marks.push(Mark {
        key: format!("ROUTE-{reference}-{key}"),
        role: "ROUTE",
        host: host.clone(),
        observation: observed,
        bounds: [x0, y0, (x1 - x0).max(1.0), (y1 - y0).max(1.0)],
        native: Native::Route(operations),
        pair: None,
        link: None,
    });
    if let Some(label) = label {
        let origin =
            point(&half["label"]).unwrap_or([(x0 + x1) / 2.0 - 42.0, (y0 + y1) / 2.0 - 24.0]);
        let seed = (direction == "outgoing" || half.get("label").is_some())
            .then(|| json!({"sheets":sheets,"geometry":xy(origin)}));
        sheet.marks.push(caption_mark(
            format!("LABEL-{reference}-{key}"),
            label,
            origin,
            host,
            seed,
        ));
    }
    Ok(())
}

// Each slide maps one logical coordinate frame to an editable, fixed-size canvas.
struct Fit {
    scale: f64,
    x: f64,
    y: f64,
}
impl Fit {
    fn for_sheet(sheet: &Sheet) -> Self {
        let mut extent = [0.0f64, 0.0f64, FRAME[0], FRAME[1]];
        for mark in &sheet.marks {
            let [x, y, w, h] = mark.bounds;
            extent = [
                extent[0].min(x),
                extent[1].min(y),
                extent[2].max(x + w),
                extent[3].max(y + h),
            ];
        }
        let scale = (FRAME[0] / (extent[2] - extent[0]))
            .min(FRAME[1] / (extent[3] - extent[1]))
            .min(1.0);
        Self {
            scale,
            x: 56.0 - scale * extent[0],
            y: 72.0 - scale * extent[1],
        }
    }
    fn box_emu(&self, [x, y, w, h]: [f64; 4]) -> [i64; 4] {
        [
            emu(self.x + self.scale * x),
            emu(self.y + self.scale * y),
            emu(self.scale * w),
            emu(self.scale * h),
        ]
    }
}
fn relationships(entries: &[(String, &str, String)]) -> String {
    let mut doc = format!(r#"<Relationships xmlns="{PK}">"#);
    for (id, kind, target) in entries {
        let _ = write!(
            doc,
            r#"<Relationship Id="{id}" Type="{R}/{kind}" Target="{}"/>"#,
            escape(target)
        );
    }
    doc.push_str("</Relationships>");
    doc
}
fn group_start() -> &'static str {
    r#"<p:nvGrpSpPr><p:cNvPr id="1" name=""/><p:cNvGrpSpPr/><p:nvPr/></p:nvGrpSpPr><p:grpSpPr><a:xfrm><a:off x="0" y="0"/><a:ext cx="0" cy="0"/><a:chOff x="0" y="0"/><a:chExt cx="0" cy="0"/></a:xfrm></p:grpSpPr>"#
}
fn transform(prefix: &str, [x, y, w, h]: [i64; 4], rotation: f64) -> String {
    let rot = (rotation.rem_euclid(360.0) * 60000.0).round() as i64;
    let rotation = if rot == 0 {
        String::new()
    } else {
        format!(r#" rot="{rot}""#)
    };
    format!(
        r#"<{prefix}:xfrm{rotation}><a:off x="{x}" y="{y}"/><a:ext cx="{w}" cy="{h}"/></{prefix}:xfrm>"#
    )
}
fn text_body(prefix: &str, caption: &str, size: i32, align: &str) -> String {
    format!(
        r#"<{prefix}:txBody><a:bodyPr wrap="square" anchor="ctr" lIns="24000" rIns="24000" tIns="14000" bIns="14000"/><a:lstStyle/><a:p><a:pPr algn="{align}"/><a:r><a:rPr lang="en-US" sz="{size}"/><a:t>{}</a:t></a:r></a:p></{prefix}:txBody>"#,
        escape(caption)
    )
}
fn prelude(frame: bool, key: &str, id: usize, tag: Option<&str>, link: Option<&str>) -> String {
    let mut text = format!(r#"<p:cNvPr id="{id}" name="{}">"#, escape(key));
    if let Some(link) = link {
        let _ = write!(
            text,
            r#"<a:hlinkClick r:id="{link}" action="ppaction://hlinksldjump"/>"#
        );
    }
    if frame {
        text.push_str("</p:cNvPr><p:cNvGraphicFramePr/><p:nvPr>");
    } else {
        text.push_str("</p:cNvPr><p:cNvSpPr/><p:nvPr>");
    }
    if let Some(tag) = tag {
        let _ = write!(
            text,
            r#"<p:custDataLst><p:tags r:id="{tag}"/></p:custDataLst>"#
        );
    }
    text.push_str("</p:nvPr>");
    text
}
fn shape(
    surface: [i64; 4],
    mark: &Mark,
    id: usize,
    tag: Option<&str>,
    link: Option<&str>,
) -> String {
    let size = if mark.role == "TITLE" { 2000 } else { 1200 };
    let nv = prelude(
        matches!(mark.native, Native::Table { .. }),
        &mark.key,
        id,
        tag,
        link,
    );
    match &mark.native {
        Native::Shape {
            caption,
            fill,
            rotation,
        } => {
            let xfrm = transform("a", surface, *rotation);
            let kind = match mark.role {
                "INPUT" | "OUTPUT" => "homePlate",
                "STATE" => "roundRect",
                _ => "rect",
            };
            let brush = if let Some(rgb) = fill {
                format!(
                    r#"<a:solidFill><a:srgbClr val="{rgb}"/></a:solidFill><a:ln w="12700"><a:solidFill><a:srgbClr val="486980"/></a:solidFill></a:ln>"#
                )
            } else {
                "<a:noFill/><a:ln><a:noFill/></a:ln>".into()
            };
            let mut doc = format!(
                r#"<p:sp><p:nvSpPr>{nv}</p:nvSpPr><p:spPr>{xfrm}<a:prstGeom prst="{kind}"><a:avLst/></a:prstGeom>{brush}</p:spPr>"#
            );
            if mark.role != "FRAME" {
                doc.push_str(&text_body(
                    "p",
                    caption,
                    size,
                    if mark.role == "STATE" { "ctr" } else { "l" },
                ));
            }
            doc.push_str("</p:sp>");
            doc
        }
        Native::Table {
            rows,
            widths,
            heights,
        } => {
            let xfrm = transform("p", surface, 0.0);
            let scale = surface[2] as f64 / (mark.bounds[2] * EMU);
            let mut doc = format!(
                r#"<p:graphicFrame><p:nvGraphicFramePr>{nv}</p:nvGraphicFramePr>{xfrm}<a:graphic><a:graphicData uri="{TABLE_URI}"><a:tbl><a:tblPr/><a:tblGrid>"#
            );
            for width in widths {
                let _ = write!(doc, r#"<a:gridCol w="{}"/>"#, emu(*width * scale));
            }
            doc.push_str("</a:tblGrid>");
            for (row_index, (row, height)) in rows.iter().zip(heights).enumerate() {
                let _ = write!(doc, r#"<a:tr h="{}">"#, emu(*height * scale));
                let color = if row_index == 0 {
                    "D9EAF5"
                } else if row_index % 2 == 0 {
                    "FFFFFF"
                } else {
                    "F0F6FA"
                };
                for caption in row {
                    let body = text_body("a", caption, 1050, "l");
                    let _ = write!(
                        doc,
                        r#"<a:tc>{body}<a:tcPr><a:solidFill><a:srgbClr val="{color}"/></a:solidFill></a:tcPr></a:tc>"#
                    );
                }
                doc.push_str("</a:tr>");
            }
            doc.push_str("</a:tbl></a:graphicData></a:graphic></p:graphicFrame>");
            doc
        }
        Native::Route(operations) => {
            let [x, y, w, h] = mark.bounds;
            let xfrm = transform("a", surface, 0.0);
            let mut doc = format!(
                r#"<p:sp><p:nvSpPr>{nv}</p:nvSpPr><p:spPr>{xfrm}<a:custGeom><a:avLst/><a:gdLst/><a:ahLst/><a:cxnLst/><a:rect l="l" t="t" r="r" b="b"/><a:pathLst><a:path w="{}" h="{}" fill="none">"#,
                emu(w),
                emu(h)
            );
            for (operation, vertices) in operations {
                let _ = write!(doc, "<a:{operation}>");
                for [u, v] in vertices {
                    let _ = write!(doc, r#"<a:pt x="{}" y="{}"/>"#, emu(u - x), emu(v - y));
                }
                let _ = write!(doc, "</a:{operation}>");
            }
            doc.push_str(r#"</a:path></a:pathLst></a:custGeom><a:noFill/><a:ln w="15875"><a:solidFill><a:srgbClr val="486980"/></a:solidFill><a:tailEnd type="triangle"/></a:ln></p:spPr></p:sp>"#);
            doc
        }
    }
}
fn tag_xml(tags: BTreeMap<String, String>) -> String {
    let mut doc = format!(r#"<p:tagLst xmlns:p="{P}">"#);
    for (key, value) in tags {
        let _ = write!(
            doc,
            r#"<p:tag name="{}" val="{}"/>"#,
            escape(&key),
            escape(&value)
        );
    }
    doc.push_str("</p:tagLst>");
    doc
}

struct Opc {
    parts: BTreeMap<String, String>,
    overrides: BTreeMap<String, String>,
}
impl Opc {
    fn new() -> Self {
        Self {
            parts: BTreeMap::new(),
            overrides: BTreeMap::new(),
        }
    }
    fn put(&mut self, name: impl Into<String>, value: String, content: Option<String>) {
        let name = name.into();
        if let Some(content) = content {
            self.overrides.insert(name.clone(), content);
        }
        self.parts.insert(name, value);
    }
    fn finish(mut self) -> Result<Vec<u8>> {
        let mut types = format!(
            r#"<Types xmlns="{TYPES}"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/>"#
        );
        for (name, kind) in &self.overrides {
            let _ = write!(
                types,
                r#"<Override PartName="/{name}" ContentType="{kind}"/>"#
            );
        }
        types.push_str("</Types>");
        self.put("[Content_Types].xml", types, None);
        if self.parts.len() > MAX_ENTRIES
            || self.parts.values().map(String::len).sum::<usize>() as u64 > MAX_EXPANDED
        {
            return fail("package-parts", "render exceeds portable package limits");
        }
        let mut archive = ZipWriter::new(Cursor::new(Vec::<u8>::new()));
        let options = FileOptions::default().compression_method(CompressionMethod::Deflated);
        for (name, value) in self.parts {
            io(archive.start_file(name, options))?;
            io(archive.write_all(value.as_bytes()))?;
        }
        let bytes = io(archive.finish())?.into_inner();
        if bytes.len() as u64 > MAX_FILE {
            return fail("package-size", "");
        }
        Ok(bytes)
    }
}
fn theme() -> String {
    let mut doc = format!(
        r#"<a:theme name="scjson" xmlns:a="{A}"><a:themeElements><a:clrScheme name="scjson">"#
    );
    for (name, color) in [
        ("dk1", "000000"),
        ("lt1", "FFFFFF"),
        ("dk2", "243753"),
        ("lt2", "EFF4FE"),
        ("accent1", "486980"),
        ("accent2", "518B78"),
        ("accent3", "C17648"),
        ("accent4", "8A6A8A"),
        ("accent5", "497A9C"),
        ("accent6", "BB9447"),
        ("hlink", "0563C1"),
        ("folHlink", "954F72"),
    ] {
        let _ = write!(doc, r#"<a:{name}><a:srgbClr val="{color}"/></a:{name}>"#);
    }
    doc.push_str(r#"</a:clrScheme><a:fontScheme name="scjson"><a:majorFont><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:majorFont><a:minorFont><a:latin typeface="Arial"/><a:ea typeface=""/><a:cs typeface=""/></a:minorFont></a:fontScheme><a:fmtScheme name="scjson"><a:fillStyleLst>"#);
    let brush = r#"<a:solidFill><a:schemeClr val="phClr"/></a:solidFill>"#;
    doc.push_str(&brush.repeat(3));
    doc.push_str("</a:fillStyleLst><a:lnStyleLst>");
    for width in [6350, 12700, 19050] {
        let _ = write!(
            doc,
            r#"<a:ln w="{width}">{brush}<a:prstDash val="solid"/></a:ln>"#
        );
    }
    doc.push_str("</a:lnStyleLst><a:effectStyleLst>");
    doc.push_str(&"<a:effectStyle><a:effectLst/></a:effectStyle>".repeat(3));
    doc.push_str("</a:effectStyleLst><a:bgFillStyleLst>");
    doc.push_str(&brush.repeat(3));
    doc.push_str("</a:bgFillStyleLst></a:fmtScheme></a:themeElements></a:theme>");
    doc
}
fn template(opc: &mut Opc) {
    opc.put(
        "_rels/.rels",
        relationships(&[(
            "rId1".into(),
            "officeDocument",
            "ppt/presentation.xml".into(),
        )]),
        None,
    );
    opc.put("ppt/slideMasters/slideMaster1.xml", format!(r#"<p:sldMaster xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}"><p:cSld name="scjson"><p:spTree>{}</p:spTree></p:cSld><p:clrMap bg1="lt1" tx1="dk1" bg2="lt2" tx2="dk2" accent1="accent1" accent2="accent2" accent3="accent3" accent4="accent4" accent5="accent5" accent6="accent6" hlink="hlink" folHlink="folHlink"/><p:sldLayoutIdLst><p:sldLayoutId id="2147483649" r:id="rId1"/></p:sldLayoutIdLst><p:txStyles><p:titleStyle/><p:bodyStyle/><p:otherStyle/></p:txStyles></p:sldMaster>"#, group_start()), Some(format!("{MAIN_TYPE}.slideMaster+xml")));
    opc.put(
        "ppt/slideMasters/_rels/slideMaster1.xml.rels",
        relationships(&[
            (
                "rId1".into(),
                "slideLayout",
                "../slideLayouts/slideLayout1.xml".into(),
            ),
            ("rId2".into(), "theme", "../theme/theme1.xml".into()),
        ]),
        None,
    );
    opc.put("ppt/slideLayouts/slideLayout1.xml", format!(r#"<p:sldLayout xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}" type="blank" preserve="1"><p:cSld name="Blank"><p:spTree>{}</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sldLayout>"#, group_start()), Some(format!("{MAIN_TYPE}.slideLayout+xml")));
    opc.put(
        "ppt/slideLayouts/_rels/slideLayout1.xml.rels",
        relationships(&[(
            "rId1".into(),
            "slideMaster",
            "../slideMasters/slideMaster1.xml".into(),
        )]),
        None,
    );
    opc.put(
        "ppt/theme/theme1.xml",
        theme(),
        Some(format!("{DRAW_TYPE}.theme+xml")),
    );
}

pub(super) struct Export {
    pub data: Vec<u8>,
    pub baseline: Vec<u8>,
    pub diagnostics: Vec<String>,
}
pub(super) fn export(source: &[u8], view: View) -> Result<Export> {
    let root = package::json_object(source)?;
    let mut plan = Plan {
        states: vec![],
        sheets: vec![],
        pairs: BTreeMap::new(),
        title: text(root["name"].as_str().unwrap_or("Statechart")),
        diagnostics: vec![],
    };
    plan.index(&root, &[])?;
    if !matches!(view, View::Tabular) {
        plan.bubbles()?;
    }
    if !matches!(view, View::Bubble) {
        plan.tables(&root)?;
    }
    let view_names = match view {
        View::Tabular => vec!["TABULAR"],
        View::Bubble => vec!["BUBBLE"],
        View::Both => vec!["TABULAR", "BUBBLE"],
    };
    let mut emitted: Vec<_> = plan
        .sheets
        .iter()
        .enumerate()
        .filter(|(_, sheet)| view_names.contains(&sheet.view))
        .collect();
    emitted.sort_by_key(|(index, sheet)| (sheet.view == "BUBBLE", *index));
    let numbering: BTreeMap<_, _> = emitted
        .iter()
        .enumerate()
        .map(|(index, (original, _))| (*original, index + 1))
        .collect();
    let mut objects = BTreeMap::new();
    let mut observations = BTreeMap::new();
    for (_, sheet) in &emitted {
        for mark in &sheet.marks {
            let object = Object {
                chart: "CHART".into(),
                view: sheet.view.into(),
                sheet: sheet.id.clone(),
                role: mark.role.into(),
                host: mark.host.clone(),
                pair: mark.pair.clone(),
            };
            if objects.insert(mark.key.clone(), object).is_some() {
                return fail("duplicate-object", &mark.key);
            }
            observations.insert(mark.key.clone(), mark.observation.clone());
        }
    }
    let manifest = Manifest {
        version: 1,
        instance: uuid(),
        scope: "complete".into(),
        views: view_names.into_iter().map(str::to_owned).collect(),
        roots: vec!["CHART".into()],
        charts: vec![Chart {
            id: "CHART".into(),
            encoding: "base64".into(),
            scjson: encode(source),
            digest: digest(source),
        }],
        objects,
        pairs: plan.pairs,
        positions: json!({"observations":observations}),
        omitted: vec![],
    };
    let baseline = Baseline::read(io(serde_json::to_vec(&manifest))?)?;
    let mut opc = Opc::new();
    template(&mut opc);
    let mut presentation = format!(
        r#"<p:presentation xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}"><p:sldMasterIdLst><p:sldMasterId id="2147483648" r:id="rId1"/></p:sldMasterIdLst><p:sldIdLst>"#
    );
    let mut relations = vec![
        (
            "rId1".into(),
            "slideMaster",
            "slideMasters/slideMaster1.xml".into(),
        ),
        ("rId2".into(), "customXml", "../customXml/item1.xml".into()),
    ];
    let mut next_tag = 1;
    for (index, (_, sheet)) in emitted.into_iter().enumerate() {
        let number = index + 1;
        let relation = format!("rId{}", number + 2);
        let _ = write!(
            presentation,
            r#"<p:sldId id="{}" r:id="{relation}"/>"#,
            index + 256
        );
        relations.push((relation, "slide", format!("slides/slide{number}.xml")));
        let fit = Fit::for_sheet(sheet);
        let mut slide = format!(
            r#"<p:sld xmlns:p="{P}" xmlns:a="{A}" xmlns:r="{R}"><p:cSld name="{}"><p:spTree>{}"#,
            escape(&sheet.id),
            group_start()
        );
        let title = Mark::shape(
            "Title".into(),
            "TITLE",
            Value::Null,
            Value::Null,
            [0.0; 4],
            &sheet.title,
            None,
        );
        slide.push_str(&shape(
            [emu(55.0), emu(12.0), emu(1170.0), emu(45.0)],
            &title,
            2,
            None,
            None,
        ));
        let mut rels = vec![(
            "rId1".into(),
            "slideLayout",
            "../slideLayouts/slideLayout1.xml".into(),
        )];
        let mut stacking: Vec<_> = sheet.marks.iter().collect();
        stacking.sort_by_key(|mark| match mark.role {
            "FRAME" => 0,
            "ROUTE" => 1,
            "STATE" => 2,
            _ => 3,
        });
        for (ordinal, mark) in stacking.into_iter().enumerate() {
            let tag = format!("rId{}", rels.len() + 1);
            let part = format!("tag{next_tag}.xml");
            next_tag += 1;
            rels.push((tag.clone(), "tags", format!("../tags/{part}")));
            opc.put(
                format!("ppt/tags/{part}"),
                tag_xml(baseline.tags(&mark.key)?),
                Some(format!("{MAIN_TYPE}.tags+xml")),
            );
            let link = if let Some(peer) = mark.link {
                let peer = numbering.get(&peer).ok_or("missing link destination")?;
                let id = format!("rId{}", rels.len() + 1);
                rels.push((id.clone(), "slide", format!("slide{peer}.xml")));
                Some(id)
            } else {
                None
            };
            slide.push_str(&shape(
                fit.box_emu(mark.bounds),
                mark,
                ordinal + 3,
                Some(&tag),
                link.as_deref(),
            ));
        }
        slide.push_str(
            "</p:spTree></p:cSld><p:clrMapOvr><a:masterClrMapping/></p:clrMapOvr></p:sld>",
        );
        opc.put(
            format!("ppt/slides/slide{number}.xml"),
            slide,
            Some(format!("{MAIN_TYPE}.slide+xml")),
        );
        opc.put(
            format!("ppt/slides/_rels/slide{number}.xml.rels"),
            relationships(&rels),
            None,
        );
    }
    let _ = write!(
        presentation,
        r#"</p:sldIdLst><p:sldSz cx="{}" cy="{}"/><p:notesSz cx="6858000" cy="9144000"/><p:custDataLst><p:custData r:id="rId2"/></p:custDataLst></p:presentation>"#,
        emu(PAGE[0]),
        emu(PAGE[1])
    );
    opc.put(
        "ppt/presentation.xml",
        presentation,
        Some(format!("{MAIN_TYPE}.presentation.main+xml")),
    );
    opc.put(
        "ppt/_rels/presentation.xml.rels",
        relationships(&relations),
        None,
    );
    opc.put(
        "customXml/item1.xml",
        format!(
            r#"<baseline xmlns="{NS}" version="1" encoding="base64" sha256="{}">{}</baseline>"#,
            baseline.checksum,
            encode(&baseline.bytes)
        ),
        None,
    );
    opc.put("customXml/itemProps1.xml", format!(r#"<ds:datastoreItem xmlns:ds="{DS}" ds:itemID="{{{}}}"><ds:schemaRefs/></ds:datastoreItem>"#, uuid()), Some("application/vnd.openxmlformats-officedocument.customXmlProperties+xml".into()));
    opc.put(
        "customXml/_rels/item1.xml.rels",
        relationships(&[("rId1".into(), "customXmlProps", "itemProps1.xml".into())]),
        None,
    );
    let data = opc.finish()?;
    package::inspect(&data, None, &[])?;
    Ok(Export {
        data,
        baseline: baseline.bytes,
        diagnostics: plan.diagnostics,
    })
}
