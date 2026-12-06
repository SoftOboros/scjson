//! Agent Name: rust-pptx-layout
//!
//! Part of the scjson project.
//! Developed by Softoboros Technology Inc.
//! Licensed under the BSD 1-Clause License.
//!
//! Interpret editable native shapes in each logical slide frame.

use super::package::{fail, Element, Inspection, Object, Result, A, P};
use super::render::{aliases, array, coords, metadata, number, xy, EMU, KINDS};
use serde::Serialize;
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, BTreeSet};

const TOLERANCE: f64 = 0.01 / 0.75;
const AXES: [&str; 2] = ["x", "y"];
const BRANCHES: [&str; 3] = ["tag", "label", "route"];
const DRAWING: &str = "transition_drawing";
const TABLE: &str = "pptx_table_layout";

#[derive(Clone, Copy, Debug)]
struct Matrix([f64; 6]);
impl Matrix {
    fn compose(self, right: Self) -> Self {
        let [a, b, c, d, x, y] = self.0;
        let [e, f, g, h, u, v] = right.0;
        Self([
            a * e + c * f,
            b * e + d * f,
            a * g + c * h,
            b * g + d * h,
            a * u + c * v + x,
            b * u + d * v + y,
        ])
    }
    fn inverse(self) -> Result<Self> {
        let [a, b, c, d, x, y] = self.0;
        let det = a * d - b * c;
        if det.abs() < 1e-12 {
            return fail("singular-sheet-frame", "");
        }
        Ok(Self([
            d / det,
            -b / det,
            -c / det,
            a / det,
            (c * y - d * x) / det,
            (b * x - a * y) / det,
        ]))
    }
    fn transform(self, u: f64, v: f64) -> [f64; 2] {
        let [a, b, c, d, x, y] = self.0;
        [a * u + c * v + x, b * u + d * v + y]
    }
}
fn emu_pair(node: &Element, property: &str, keys: [&str; 2]) -> Result<[f64; 2]> {
    let point = node
        .child(A, property)
        .ok_or_else(|| format!("Missing native transform {property}."))?;
    let coordinate = |key| {
        point
            .attr(key)
            .and_then(|value| value.parse::<i64>().ok())
            .map(|value| value as f64 / EMU)
            .ok_or_else(|| format!("Invalid native transform {property}.{key}."))
    };
    Ok([coordinate(keys[0])?, coordinate(keys[1])?])
}
fn matrix(node: &Element, group: bool) -> Result<(Matrix, f64, f64)> {
    let xfrm = node
        .child(P, if group { "grpSpPr" } else { "spPr" })
        .and_then(|props| props.child(A, "xfrm"))
        .or_else(|| node.child(P, "xfrm"))
        .ok_or("Missing native object transform.")?;
    let [x, y] = emu_pair(xfrm, "off", ["x", "y"])?;
    let [w, h] = emu_pair(xfrm, "ext", ["cx", "cy"])?;
    let rotation = xfrm
        .attr("rot")
        .unwrap_or("0")
        .parse::<i64>()
        .map_err(|e| e.to_string())?;
    let (sine, cosine) = (rotation as f64 / 60000.0).to_radians().sin_cos();
    let flip = |key| {
        if matches!(xfrm.attr(key), Some("true" | "1")) {
            -1.0
        } else {
            1.0
        }
    };
    let [a, b, c, d] = [
        cosine * flip("flipH"),
        sine * flip("flipH"),
        -sine * flip("flipV"),
        cosine * flip("flipV"),
    ];
    let mut xf = Matrix([
        a,
        b,
        c,
        d,
        x + w / 2.0 - (a * w + c * h) / 2.0,
        y + h / 2.0 - (b * w + d * h) / 2.0,
    ]);
    if group {
        let [u, v] = emu_pair(xfrm, "chOff", ["x", "y"])?;
        let [cw, ch] = emu_pair(xfrm, "chExt", ["cx", "cy"])?;
        if cw <= 0.0 || ch <= 0.0 {
            return fail("singular-enclosing-group", "");
        }
        xf = xf.compose(Matrix([w / cw, 0.0, 0.0, h / ch, -u * w / cw, -v * h / ch]));
    }
    Ok((xf, w, h))
}
fn native<'a>(root: &'a Element, path: &[usize]) -> Result<(&'a Element, Matrix, f64, f64)> {
    let mut node = root;
    let mut groups = Vec::new();
    for index in path {
        if node.is(P, "grpSp") {
            groups.push(matrix(node, true)?.0);
        }
        node = node.children.get(*index).ok_or("Missing bound object.")?;
    }
    let (mut xf, w, h) = matrix(node, false)?;
    for group in groups.into_iter().rev() {
        xf = group.compose(xf);
    }
    Ok((node, xf, w, h))
}
fn checked_node<'a>(root: &'a Element, path: &[usize]) -> Option<&'a Element> {
    path.iter()
        .try_fold(root, |parent, index| parent.children.get(*index))
}
fn round(value: f64) -> f64 {
    (value * 1e8).round() / 1e8
}
fn decimal(value: f64) -> String {
    round(value).to_string()
}

#[derive(Clone, Debug, Eq, Ord, PartialEq, PartialOrd, Serialize)]
pub(super) struct Field {
    chart: String,
    kind: String,
    // Each member is a JSON-encoded locator component. Serializing reviews unpacks them.
    #[serde(serialize_with = "encode_owner")]
    owner: Vec<String>,
    name: String,
}
fn encode_owner<S: serde::Serializer>(
    owner: &[String],
    serializer: S,
) -> std::result::Result<S::Ok, S::Error> {
    let values: Vec<Value> = owner
        .iter()
        .map(|item| serde_json::from_str(item).expect("encoded field component"))
        .collect();
    values.serialize(serializer)
}
impl Field {
    fn new(chart: &str, kind: &str, owner: Vec<Value>, name: &str) -> Self {
        Self {
            chart: chart.into(),
            kind: kind.into(),
            owner: owner.into_iter().map(|item| item.to_string()).collect(),
            name: name.into(),
        }
    }
    fn owner(&self, index: usize) -> Value {
        self.owner
            .get(index)
            .and_then(|item| serde_json::from_str(item).ok())
            .unwrap_or_default()
    }
}
#[derive(Clone)]
struct Observation {
    field: Field,
    value: Value,
    physical: bool,
    seed: Option<Value>,
}
#[derive(Serialize)]
pub(super) struct Change {
    id: usize,
    field: Field,
    before: Value,
    after: Value,
    #[serde(skip)]
    seed: Option<Value>,
}
#[derive(Serialize)]
pub(super) struct Conflict {
    field: Field,
    chart_value: Value,
    deck_values: Vec<Value>,
}
#[derive(Serialize)]
pub(super) struct Review {
    pub changes: Vec<Change>,
    conflicts: Vec<Conflict>,
    pub diagnostics: Vec<String>,
}
impl Review {
    pub fn apply(&self, selected: &BTreeSet<usize>, chart: &mut Value) -> Result<()> {
        if selected
            .iter()
            .any(|id| *id == 0 || *id > self.changes.len())
        {
            return fail(
                "invalid-selection",
                "The selected change is absent from this review.",
            );
        }
        for change in self
            .changes
            .iter()
            .filter(|item| selected.contains(&item.id))
        {
            set(
                chart,
                &change.field,
                change.after.clone(),
                change.seed.as_ref(),
            )?;
        }
        Ok(())
    }
}

fn changed(value: &Value, original: &Value, physical: bool) -> bool {
    if let (Some(one), Some(two)) = (number(value), number(original)) {
        return (one - two).abs() > if physical { TOLERANCE } else { 0.0 };
    }
    match (value, original) {
        (Value::Object(one), Value::Object(two)) if one.keys().eq(two.keys()) => one
            .iter()
            .any(|(key, item)| changed(item, &two[key], physical)),
        (Value::Array(one), Value::Array(two)) if one.len() == two.len() => {
            one.iter().zip(two).any(|(a, b)| changed(a, b, physical))
        }
        _ => value != original,
    }
}
fn caption(element: &Element) -> String {
    let mut result = String::new();
    let mut stack = vec![element];
    while let Some(node) = stack.pop() {
        if node.is(A, "t") {
            result.push_str(&node.text);
        }
        stack.extend(node.children.iter().rev());
    }
    result
}
fn descendant<'a>(root: &'a Element, name: &str) -> Option<&'a Element> {
    if root.is(A, name) {
        return Some(root);
    }
    root.children
        .iter()
        .find_map(|child| descendant(child, name))
}
fn branch_owner(host: &Value) -> Result<Vec<Value>> {
    let parent = host["source"]
        .as_array()
        .ok_or("Missing transition source scope.")?;
    if parent.is_empty()
        || host["transition"].as_u64().is_none()
        || host["target"].as_u64().is_none()
        || host["target_id"].as_str().is_none()
        || !matches!(
            host["direction"].as_str(),
            Some("local" | "incoming" | "outgoing")
        )
    {
        return fail("invalid-transition-locator", "");
    }
    Ok(vec![
        Value::Array(parent.clone()),
        host["transition"].clone(),
        host["target"].clone(),
        host["target_id"].clone(),
        host["direction"].clone(),
    ])
}

fn collect_route(
    node: &Element,
    xf: Matrix,
    w: f64,
    h: f64,
) -> Result<(Vec<String>, BTreeMap<String, Value>)> {
    let path_list = descendant(node, "pathLst").ok_or("Missing editable path.")?;
    let mut paths = path_list.children.iter().filter(|node| node.is(A, "path"));
    let path = paths.next().ok_or("Missing editable path.")?;
    if paths.next().is_some() {
        return fail("invalid-path", "Expected one editable freeform path.");
    }
    let dimension = |key| {
        path.attr(key)
            .and_then(|value| value.parse::<i64>().ok())
            .filter(|value| *value > 0)
            .map(|value| value as f64)
            .ok_or("Invalid freeform coordinate extent.")
    };
    let (cx, cy) = (dimension("w")?, dimension("h")?);
    let (mut commands, mut points) = (Vec::new(), BTreeMap::new());
    for (i, operation) in path.children.iter().enumerate() {
        let names: &[&str] = match operation.name.as_str() {
            "moveTo" if i == 0 => &["start"],
            "lnTo" if i > 0 => &["end"],
            "cubicBezTo" if i > 0 => &["first", "second", "end"],
            _ => return fail("invalid-path", "Unsupported freeform segment sequence."),
        };
        if operation.children.len() != names.len() {
            return fail("invalid-path", "Wrong number of native path points.");
        }
        commands.push(operation.name.clone());
        for (name, node) in names.iter().zip(&operation.children) {
            if !node.is(A, "pt") {
                return fail("invalid-path", "Invalid native path point.");
            }
            let coordinate = |axis| {
                node.attr(axis)
                    .and_then(|value| value.parse::<i64>().ok())
                    .map(|value| value as f64)
                    .ok_or("Invalid native path coordinate.")
            };
            let [x, y] = xf.transform(coordinate("x")? * w / cx, coordinate("y")? * h / cy);
            let identifier = if i == 0 {
                name.to_string()
            } else {
                format!("{}.{name}", i - 1)
            };
            points.insert(format!("{identifier}.x"), json!(round(x)));
            points.insert(format!("{identifier}.y"), json!(round(y)));
        }
    }
    Ok((commands, points))
}

fn observations(
    deck: &Inspection,
    object: &Object,
    node: &Element,
    source: (&Element, &[usize]),
    frame: Matrix,
    record: &Value,
    issues: &mut Vec<String>,
) -> Result<Vec<Observation>> {
    let kind = record["kind"].as_str().ok_or("Invalid observation kind.")?;
    let values = &record["values"];
    if values["caption"]
        .as_str()
        .is_some_and(|saved| caption(node) != saved)
    {
        issues.push("Chart-derived caption changed.".into());
    }
    let mut found = Vec::new();
    if kind == "caption" {
        return Ok(found);
    }
    let (_, native, w, h) = native(source.0, source.1)?;
    let xf = frame.compose(native);
    let mut observe = |field, value: Value, before: &Value, physical| {
        if changed(&value, before, physical) {
            found.push(Observation {
                field,
                value,
                physical,
                seed: record.get("seed").cloned(),
            });
        }
    };
    if kind == "route" {
        let (commands, points) = collect_route(node, xf, w, h)?;
        let expected = values["points"]
            .as_object()
            .ok_or("Invalid reviewed route points.")?;
        if json!(commands) != values["commands"] || !points.keys().eq(expected.keys()) {
            return fail("invalid-path", "The route changes its segment sequence.");
        }
        let owner = branch_owner(&object.host)?;
        for (name, point) in points {
            observe(
                Field::new(&object.chart, kind, owner.clone(), &name),
                point,
                &expected[&name],
                true,
            );
        }
        return Ok(found);
    }
    let [a, b, c, d, x, y] = xf.0;
    let (sx, sy) = (a.hypot(b), c.hypot(d));
    let (sine, cosine) = number(&values["rotation"])
        .unwrap_or_default()
        .to_radians()
        .sin_cos();
    if sx <= 0.0
        || sy <= 0.0
        || [
            (a / sx - cosine).abs(),
            (b / sx - sine).abs(),
            (c / sy + sine).abs(),
            (d / sy - cosine).abs(),
        ]
        .iter()
        .any(|n| *n > 1e-6)
    {
        return fail(
            "invalid-transform",
            "The object changes orientation relative to its sheet.",
        );
    }
    let origin = [
        round(x + (a * w + c * h - sx * w) / 2.0),
        round(y + (b * w + d * h - sy * h) / 2.0),
    ];
    if let Some(size) = values.get("size") {
        if changed(&json!([round(w * sx), round(h * sy)]), size, true) {
            return fail(
                "invalid-transform",
                "The object changes size relative to its sheet.",
            );
        }
    }
    match kind {
        "state" | "tag" | "label" => {
            let owner = if kind == "state" {
                array(&object.host["state"]).to_vec()
            } else {
                branch_owner(&object.host)?
            };
            if owner.is_empty() {
                return fail("invalid-state-locator", "");
            }
            if kind == "tag" {
                let pair = object
                    .pair
                    .as_ref()
                    .and_then(|key| deck.baseline.manifest.pairs.get(key))
                    .ok_or("Missing tag pair.")?;
                let fields = ["source", "transition", "target", "target_id"];
                for member in pair {
                    let peer = &deck.baseline.manifest.objects[member];
                    let direction = if peer.role == "OUTPUT" {
                        "outgoing"
                    } else {
                        "incoming"
                    };
                    if peer.host["direction"] != direction
                        || fields.iter().any(|key| peer.host[key] != object.host[key])
                    {
                        return fail(
                            "invalid-tag-pair",
                            "Paired tags do not identify the same authored branch.",
                        );
                    }
                }
            }
            for (index, axis) in AXES.into_iter().enumerate() {
                if kind == "state"
                    && values
                        .get("axes")
                        .is_some_and(|axes| !array(axes).iter().any(|key| key == axis))
                {
                    continue;
                }
                observe(
                    Field::new(&object.chart, kind, owner.clone(), axis),
                    json!(origin[index]),
                    &values["origin"][axis],
                    true,
                );
            }
        }
        "table" => {
            let table = descendant(node, "tbl").ok_or("Missing native table.")?;
            let grid = table
                .child(A, "tblGrid")
                .ok_or("Missing native table grid.")?;
            let dimension = |node: &Element, key, scale| {
                node.attr(key)
                    .and_then(|value| value.parse::<i64>().ok())
                    .map(|value| round(value as f64 / EMU * scale))
                    .ok_or("Invalid native table dimension.")
            };
            let columns: Vec<_> = grid
                .children
                .iter()
                .filter(|col| col.is(A, "gridCol"))
                .map(|col| dimension(col, "w", a))
                .collect::<std::result::Result<_, _>>()?;
            let (mut order, mut rows, mut heights) = (Vec::new(), BTreeMap::new(), BTreeMap::new());
            for row in table.children.iter().filter(|row| row.is(A, "tr")) {
                let cells: Vec<_> = row
                    .children
                    .iter()
                    .filter(|cell| cell.is(A, "tc"))
                    .map(caption)
                    .collect();
                let key = cells
                    .first()
                    .map(|cell| cell.trim().to_string())
                    .ok_or("Missing native table row identity.")?;
                if key.is_empty()
                    || cells.len() != columns.len()
                    || rows.insert(key.clone(), cells).is_some()
                {
                    return fail(
                        "invalid-table",
                        "Missing or duplicate native table row identity, or wrong cell count.",
                    );
                }
                order.push(key.clone());
                heights.insert(key, dimension(row, "h", d)?);
            }
            if array(&values["row_order"])
                .iter()
                .filter_map(Value::as_str)
                .collect::<BTreeSet<_>>()
                != rows.keys().map(String::as_str).collect()
                || array(&values["column_widths"]).len() != columns.len()
            {
                return fail(
                    "invalid-table",
                    "The native table no longer covers the reviewed rows and columns.",
                );
            }
            if let Some(captions) = record["captions"].as_object() {
                for (key, expected) in captions {
                    let cells = rows.get(key).ok_or("Missing caption row identity.")?;
                    if expected.as_object().is_some_and(|items| {
                        items.iter().any(|(index, value)| {
                            index
                                .parse::<usize>()
                                .ok()
                                .and_then(|i| cells.get(i))
                                .map(String::as_str)
                                != value.as_str()
                        })
                    }) {
                        issues.push(format!("Chart-derived table text changed in {key}."));
                    }
                }
            }
            for (field, value) in [
                ("origin", xy(origin)),
                ("row_order", json!(order)),
                ("column_widths", json!(columns)),
                ("row_heights", json!(heights)),
            ] {
                observe(
                    Field::new(
                        &object.chart,
                        kind,
                        vec![object.host["table"].clone()],
                        field,
                    ),
                    value,
                    &values[field],
                    field != "row_order",
                );
            }
            for cell in array(&record["coordinate_cells"]) {
                let axis = cell["axis"]
                    .as_str()
                    .filter(|axis| AXES.contains(axis))
                    .ok_or("Invalid coordinate axis.")?;
                let row = cell["row"]
                    .as_str()
                    .and_then(|key| rows.get(key))
                    .ok_or("Invalid coordinate row.")?;
                let column = cell["column"]
                    .as_u64()
                    .filter(|&index| index > 0 && index < columns.len() as u64)
                    .ok_or("Invalid coordinate column.")?;
                let value = json!(row[column as usize].trim());
                if number(&value).is_none() {
                    issues.push(format!("Invalid {axis} coordinate in row {}.", row[0]));
                    continue;
                }
                if number(&cell["baseline"]).is_none() {
                    return fail("invalid-table", "Invalid baseline decimal.");
                }
                observe(
                    Field::new(&object.chart, "state", array(&cell["state"]).to_vec(), axis),
                    value,
                    &cell["baseline"],
                    false,
                );
            }
        }
        _ => return fail("unsupported-editable-object", kind),
    }
    Ok(found)
}

fn locate(root: &Value, ids: &Value) -> Result<Vec<(&'static str, usize)>> {
    let ids = ids
        .as_array()
        .filter(|ids| !ids.is_empty())
        .ok_or("A state locator must give its scoped ID path.")?;
    let (mut path, mut node) = (Vec::new(), root);
    for id in ids {
        let key = id.as_str().ok_or("Invalid state locator.")?;
        let found = if let Some(anonymous) = key.strip_prefix('@') {
            let (kind, index) = anonymous
                .split_once(':')
                .ok_or("Invalid anonymous state locator.")?;
            let kind = KINDS
                .into_iter()
                .find(|known| *known == kind)
                .ok_or("Invalid anonymous state kind.")?;
            let index = index
                .parse::<usize>()
                .map_err(|_| "Invalid anonymous state index.")?;
            let child = array(&node[kind])
                .get(index)
                .filter(|child| !child["id"].is_string())
                .ok_or("Anonymous state identity changed.")?;
            (kind, index, child)
        } else {
            let matches: Vec<_> = KINDS
                .into_iter()
                .flat_map(|kind| {
                    array(&node[kind])
                        .iter()
                        .enumerate()
                        .filter_map(move |(index, child)| {
                            (child["id"].as_str() == Some(key)).then_some((kind, index, child))
                        })
                })
                .collect();
            let [only] = matches.as_slice() else {
                return fail("invalid-state-locator", key);
            };
            *only
        };
        path.push((found.0, found.1));
        node = found.2;
    }
    Ok(path)
}
fn state_ref<'a>(root: &'a Value, ids: &Value) -> Result<&'a Value> {
    let path = locate(root, ids)?;
    Ok(path
        .iter()
        .fold(root, |node, (kind, index)| &node[*kind][*index]))
}
fn state_mut<'a>(root: &'a mut Value, ids: &Value) -> Result<&'a mut Value> {
    let path = locate(root, ids)?;
    Ok(path
        .into_iter()
        .fold(root, |node, (kind, index)| &mut node[kind][index]))
}
fn attrs(node: &mut Value) -> Result<&mut Map<String, Value>> {
    let node = node.as_object_mut().ok_or("Invalid chart owner.")?;
    node.entry("other_attributes")
        .or_insert_with(|| json!({}))
        .as_object_mut()
        .ok_or("Invalid chart extension object.".into())
}
fn extension(node: &Value, field: &str) -> Result<(Value, bool)> {
    if let Some(member) = node["other_attributes"].get(field) {
        let value = metadata(member)
            .filter(|value| value["version"] == 1)
            .ok_or("Expected a version 1 layout extension.")?;
        return Ok((value, member.is_string()));
    }
    Ok((
        if field == DRAWING {
            json!({"version":1,"branches":[]})
        } else {
            json!({"version":1,"tables":{}})
        },
        true,
    ))
}
fn transition_slot(state: &Value, field: &Field) -> Result<usize> {
    let index = field.owner(1).as_u64().ok_or("Invalid transition index.")? as usize;
    let slot = field.owner(2).as_u64().ok_or("Invalid target index.")? as usize;
    let id = field.owner(3);
    let transition = array(&state["transition"])
        .get(index)
        .ok_or("Invalid transition index.")?;
    let targets = array(&transition["target"]);
    if !id.is_string()
        || targets.get(slot) != Some(&id)
        || targets.iter().filter(|branch| **branch == id).count() != 1
    {
        return fail(
            "invalid-transition-locator",
            "Ambiguous transition target mapping.",
        );
    }
    Ok(index)
}
fn half<'a>(
    drawing: &'a mut Value,
    field: &Field,
    seed: Option<&Value>,
) -> Result<Option<&'a mut Value>> {
    let id = field.owner(3);
    let direction = field.owner(4);
    let direction = direction
        .as_str()
        .filter(|name| matches!(*name, "local" | "outgoing" | "incoming"))
        .ok_or("Invalid branch direction.")?;
    let branches = drawing["branches"]
        .as_array_mut()
        .ok_or("Invalid drawing branch list.")?;
    let matches: Vec<_> = branches
        .iter()
        .enumerate()
        .filter(|(_, record)| record["target"] == id)
        .map(|(i, _)| i)
        .collect();
    let index = match matches.as_slice() {
        [index] => *index,
        [] if seed.is_none() => return Ok(None),
        [] => {
            branches.push(json!({"target":id}));
            branches.len() - 1
        }
        _ => {
            return fail(
                "invalid-drawing",
                "Expected one drawing branch per authored target.",
            )
        }
    };
    let branch = branches[index]
        .as_object_mut()
        .ok_or("Invalid drawing branch.")?;
    if let Some(seed) = seed {
        let sheets = seed["sheets"].as_object().ok_or("Missing sheet seed.")?;
        if branch.contains_key("local") && sheets.len() > 1 {
            return fail(
                "invalid-drawing",
                "The authored drawing uses another sheet.",
            );
        }
        for (key, value) in sheets {
            if !matches!(key.as_str(), "local" | "outgoing" | "incoming") {
                return fail("invalid-drawing", "Invalid seed sheet.");
            }
            let half = branch
                .entry(key.clone())
                .or_insert_with(|| json!({"sheet":value}));
            if half["sheet"] != *value {
                return fail(
                    "invalid-drawing",
                    "The authored drawing uses another sheet.",
                );
            }
        }
    }
    Ok(branch.get_mut(direction))
}
fn branch_point<'a>(
    half: &'a mut Value,
    field: &Field,
    seed: Option<&Value>,
) -> Result<Option<&'a mut Map<String, Value>>> {
    let key = match field.kind.as_str() {
        "tag" => "tag",
        "label" => "label",
        "route" => "path",
        _ => return fail("unknown-field", ""),
    };
    let member = half
        .as_object_mut()
        .ok_or("Invalid authored drawing half.")?;
    if let Some(seed) = seed {
        if !seed["geometry"].is_object() {
            return fail("invalid-drawing", "Missing geometry seed.");
        }
        member
            .entry(key)
            .or_insert_with(|| seed["geometry"].clone());
    }
    let Some(member) = member.get_mut(key) else {
        return Ok(None);
    };
    let point = match key {
        "tag" => member.get_mut("origin"),
        "label" => Some(member),
        _ => {
            let parts: Vec<&str> = field.name.split('.').collect();
            match parts.as_slice() {
                ["start", _axis] => member.get_mut("start"),
                [index, name @ ("first" | "second" | "end"), _axis] => {
                    let index = index
                        .parse::<usize>()
                        .map_err(|_| "Invalid path segment index.")?;
                    member
                        .get_mut("segments")
                        .and_then(Value::as_array_mut)
                        .and_then(|records| records.get_mut(index))
                        .and_then(|point| point.get_mut(*name))
                }
                _ => return fail("invalid-route", "Unknown path point."),
            }
        }
    };
    match point {
        Some(point) => Ok(Some(
            point.as_object_mut().ok_or("Invalid authored point.")?,
        )),
        None => Ok(None),
    }
}
fn axis(field: &Field) -> Result<&str> {
    field
        .name
        .rsplit('.')
        .next()
        .filter(|name| AXES.contains(name))
        .ok_or("Invalid coordinate axis.".into())
}
fn saved(chart: &Value, field: &Field) -> Result<Value> {
    match field.kind.as_str() {
        "state" => {
            let state = state_ref(
                chart,
                &Value::Array(
                    field
                        .owner
                        .iter()
                        .map(|s| serde_json::from_str(s).expect("encoded state scope"))
                        .collect(),
                ),
            )?;
            Ok(coords(&state["other_attributes"], axis(field)?)?
                .map(|(_, text)| json!(text))
                .unwrap_or_default())
        }
        "table" => {
            let (layout, _) = extension(chart, TABLE)?;
            let owner = field.owner(0);
            let id = owner.as_str().ok_or("Missing table ID.")?;
            Ok(layout["tables"][id][&field.name].clone())
        }
        _ => {
            let state = state_ref(chart, &field.owner(0))?;
            let transition = &state["transition"][transition_slot(state, field)?];
            let (mut drawing, _) = extension(transition, DRAWING)?;
            let Some(half) = half(&mut drawing, field, None)? else {
                return Ok(Value::Null);
            };
            let Some(point) = branch_point(half, field, None)? else {
                return Ok(Value::Null);
            };
            Ok(point.get(axis(field)?).cloned().unwrap_or_default())
        }
    }
}
fn coordinate_value(old: &Value, value: f64) -> Value {
    if old.is_string() {
        json!(decimal(value))
    } else {
        json!(value)
    }
}
fn set(chart: &mut Value, field: &Field, value: Value, seed: Option<&Value>) -> Result<()> {
    match field.kind.as_str() {
        "state" => {
            let axis = axis(field)?;
            let state = state_mut(
                chart,
                &Value::Array(
                    field
                        .owner
                        .iter()
                        .map(|s| serde_json::from_str(s).expect("encoded state scope"))
                        .collect(),
                ),
            )?;
            let attrs = attrs(state)?;
            let numeric = number(&value).ok_or("Invalid state coordinate.")?;
            let mut updated = false;
            for name in aliases(axis) {
                if let Some(old) = attrs.get_mut(name) {
                    *old = coordinate_value(old, numeric);
                    updated = true;
                }
            }
            if let Some(position) = attrs.get_mut("position") {
                if let Some(object) = position.as_object_mut() {
                    let old = object.get_mut(axis).ok_or("Invalid position axis.")?;
                    *old = coordinate_value(old, numeric);
                } else {
                    let (x, y) = position
                        .as_str()
                        .and_then(|text| text.split_once(','))
                        .ok_or("Invalid position extension.")?;
                    *position = json!(if axis == "x" {
                        format!("{},{y}", decimal(numeric))
                    } else {
                        format!("{x},{}", decimal(numeric))
                    });
                }
                updated = true;
            }
            if !updated {
                attrs.insert(format!("position_{axis}"), json!(decimal(numeric)));
            }
        }
        "table" => {
            let (mut layout, _) = extension(chart, TABLE)?;
            let owner = field.owner(0);
            let id = owner.as_str().ok_or("Missing table ID.")?;
            let tables = layout["tables"]
                .as_object_mut()
                .ok_or("Invalid table metadata.")?;
            let items = tables
                .entry(id)
                .or_insert_with(|| json!({}))
                .as_object_mut()
                .ok_or("Invalid authored table.")?;
            items.insert(field.name.clone(), value);
            attrs(chart)?.insert(TABLE.into(), json!(layout.to_string()));
        }
        _ => {
            let state = state_mut(chart, &field.owner(0))?;
            let index = transition_slot(state, field)?;
            let transition = &mut state["transition"][index];
            let (mut drawing, lexical) = extension(transition, DRAWING)?;
            let half = half(&mut drawing, field, seed)?.ok_or("Missing branch seed.")?;
            let point = branch_point(half, field, seed)?.ok_or("Missing point seed.")?;
            point.insert(
                axis(field)?.into(),
                json!(number(&value).ok_or("Invalid point value.")?),
            );
            attrs(transition)?.insert(
                DRAWING.into(),
                if lexical {
                    json!(drawing.to_string())
                } else {
                    drawing
                },
            );
        }
    }
    Ok(())
}
fn erase_layout(node: &mut Value, kind: &str) {
    let Some(object) = node.as_object_mut() else {
        return;
    };
    if let Some(attrs) = object
        .get_mut("other_attributes")
        .and_then(Value::as_object_mut)
    {
        match kind {
            "root" => {
                attrs.remove(TABLE);
            }
            "transition" => {
                attrs.remove(DRAWING);
            }
            _ => {
                attrs.remove("position");
                for axis in AXES {
                    for key in aliases(axis) {
                        attrs.remove(key);
                    }
                }
            }
        }
        if attrs.is_empty() {
            object.remove("other_attributes");
        }
    }
    for kind in KINDS.into_iter().chain(["transition"]) {
        if let Some(children) = object.get_mut(kind).and_then(Value::as_array_mut) {
            for child in children {
                erase_layout(child, kind);
            }
        }
    }
}
fn behavior(chart: &Value, kind: &str) -> Value {
    let mut chart = chart.clone();
    erase_layout(&mut chart, kind);
    chart
}
fn path_kinds(state: &Value, field: &Field) -> Result<Vec<Value>> {
    let transition = &state["transition"][transition_slot(state, field)?];
    let (mut drawing, _) = extension(transition, DRAWING)?;
    Ok(half(&mut drawing, field, None)?
        .map(|half| {
            array(&half["path"]["segments"])
                .iter()
                .map(|segment| segment["kind"].clone())
                .collect()
        })
        .unwrap_or_default())
}
fn check_order(original: &Value, current: &Value, field: &Field) -> Result<()> {
    let source = field.owner(0);
    let old = state_ref(original, &source)?;
    let new = state_ref(current, &source)?;
    let index = transition_slot(old, field)?;
    transition_slot(new, field)?;
    let identity = behavior(&old["transition"][index], "transition");
    let siblings: Vec<_> = array(&old["transition"])
        .iter()
        .enumerate()
        .filter_map(|(index, row)| (behavior(row, "transition") == identity).then_some(index))
        .collect();
    if siblings.len() > 1
        && siblings
            .iter()
            .any(|&index| old["transition"][index] != new["transition"][index])
    {
        return fail(
            "ambiguous-transition-order",
            "Indistinguishable authored siblings.",
        );
    }
    if field.kind == "route" && path_kinds(old, field)? != path_kinds(new, field)? {
        return fail(
            "invalid-path",
            "The current chart changes the route's segment sequence.",
        );
    }
    Ok(())
}
type Sheet = (String, String, String, String);
fn sheet(object: &Object, slide: &str) -> Sheet {
    (
        slide.into(),
        object.chart.clone(),
        object.view.clone(),
        object.sheet.clone(),
    )
}
pub(super) fn review(
    deck: &Inspection,
    chart_id: &str,
    original: &Value,
    current: &Value,
) -> Result<Review> {
    let mut review = Review {
        changes: vec![],
        conflicts: vec![],
        diagnostics: vec![],
    };
    if behavior(original, "root") != behavior(current, "root") {
        review
            .diagnostics
            .push(format!("Stale chart behavior for {chart_id}."));
        return Ok(review);
    }
    let Some(records) = deck.baseline.manifest.positions.get("observations") else {
        return Ok(review);
    };
    let records = records.as_object().ok_or("invalid-layout-observations")?;
    if records.iter().any(|(id, record)| {
        !deck.baseline.manifest.objects.contains_key(id) || !record["kind"].is_string()
    }) {
        return fail("invalid-layout-observations", "");
    }
    let mut frames = BTreeMap::<Sheet, Option<Matrix>>::new();
    for binding in &deck.bindings {
        let Some(record) = records
            .get(&binding.key)
            .filter(|record| record["kind"] == "frame")
        else {
            continue;
        };
        let object = &deck.baseline.manifest.objects[&binding.key];
        let key = sheet(object, &binding.slide);
        if frames.contains_key(&key) {
            frames.insert(key, None);
            review
                .diagnostics
                .push(format!("{}: duplicate sheet frame.", binding.key));
            continue;
        }
        let result = (|| {
            let dimensions = array(&record["dimensions"]);
            let [width, height] = dimensions else {
                return fail("invalid-frame", "Expected two frame dimensions.");
            };
            let width = number(width)
                .filter(|value| *value > 0.0)
                .ok_or("Invalid frame width.")?;
            let height = number(height)
                .filter(|value| *value > 0.0)
                .ok_or("Invalid frame height.")?;
            let (_, native, w, h) = native(&deck.slides[&binding.slide], &binding.path)?;
            if w <= 0.0 || h <= 0.0 {
                return fail("singular-sheet-frame", "");
            }
            native
                .compose(Matrix([w / width, 0.0, 0.0, h / height, 0.0, 0.0]))
                .inverse()
        })();
        match result {
            Ok(matrix) => {
                frames.insert(key, Some(matrix));
            }
            Err(error) => {
                frames.insert(key, None);
                review.diagnostics.push(format!("{}: {error}", binding.key));
            }
        }
    }
    let mut groups: BTreeMap<Field, Vec<Observation>> = BTreeMap::new();
    for binding in &deck.bindings {
        let object = &deck.baseline.manifest.objects[&binding.key];
        if object.chart != chart_id {
            continue;
        }
        let Some(record) = records
            .get(&binding.key)
            .filter(|record| record["kind"] != "frame")
        else {
            continue;
        };
        let key = sheet(object, &binding.slide);
        let Some(frame) = frames.get(&key).copied().flatten() else {
            review.diagnostics.push(format!(
                "{}: An intact sheet frame is required.",
                binding.key
            ));
            continue;
        };
        let root = &deck.slides[&binding.slide];
        let element = checked_node(root, &binding.path).ok_or("Missing bound element.")?;
        let mut issues = Vec::new();
        match observations(
            deck,
            object,
            element,
            (root, &binding.path),
            frame,
            record,
            &mut issues,
        ) {
            Ok(found) => {
                for observation in found {
                    groups
                        .entry(observation.field.clone())
                        .or_default()
                        .push(observation);
                }
            }
            Err(error) => issues.push(error),
        }
        review.diagnostics.extend(
            issues
                .into_iter()
                .map(|issue| format!("{}: {issue}", binding.key)),
        );
    }
    for (field, items) in groups {
        let result = (|| {
            let after = items
                .iter()
                .min_by_key(|item| item.physical)
                .ok_or("Empty layout observation.")?;
            let (old, now) = (saved(original, &field)?, saved(current, &field)?);
            if BRANCHES.contains(&field.kind.as_str()) {
                check_order(original, current, &field)?;
            }
            let conflict = if items
                .iter()
                .any(|item| changed(&item.value, &after.value, item.physical || after.physical))
            {
                Some("conflicting edits between views.")
            } else if !now.is_null() && !changed(&after.value, &now, after.physical) {
                return Ok(());
            } else if changed(&now, &old, false) {
                Some("position changed in both the chart and deck.")
            } else {
                None
            };
            if let Some(reason) = conflict {
                review
                    .diagnostics
                    .push(format!("{} {}: {reason}", field.kind, field.name));
                review.conflicts.push(Conflict {
                    field: field.clone(),
                    chart_value: now,
                    deck_values: items.iter().map(|item| item.value.clone()).collect(),
                });
            } else {
                // A structurally incompatible observation must not be offered for acceptance.
                let mut probe = current.clone();
                set(&mut probe, &field, after.value.clone(), after.seed.as_ref())?;
                review.changes.push(Change {
                    id: review.changes.len() + 1,
                    field: field.clone(),
                    before: now,
                    after: after.value.clone(),
                    seed: after.seed.clone(),
                });
            }
            Ok::<(), String>(())
        })();
        if let Err(error) = result {
            review
                .diagnostics
                .push(format!("{} {}: {error}", field.kind, field.name));
        }
    }
    Ok(review)
}
