//! Agent Name: rust-pptx-package
//!
//! Part of the scjson project.
//! Developed by Softoboros Technology Inc.
//! Licensed under the BSD 1-Clause License.
//!
//! Read bounded OOXML packages and verify their portable SCJSON baseline.

use base64::{engine::general_purpose::STANDARD, Engine};
use serde::de::{self, MapAccess, SeqAccess, Visitor};
use serde::{Deserialize, Deserializer, Serialize};
use serde_json::Value;
use std::collections::{BTreeMap, BTreeSet};
use std::fs::File;
use std::io::{Cursor, Read};
use std::path::Path;
use xml::reader::{EventReader, XmlEvent};
use zip::ZipArchive;

pub(super) const P: &str = "http://schemas.openxmlformats.org/presentationml/2006/main";
pub(super) const A: &str = "http://schemas.openxmlformats.org/drawingml/2006/main";
pub(super) const R: &str = "http://schemas.openxmlformats.org/officeDocument/2006/relationships";
pub(super) const PK: &str = "http://schemas.openxmlformats.org/package/2006/relationships";
pub(super) const DS: &str = "http://schemas.openxmlformats.org/officeDocument/2006/customXml";
pub(super) const NS: &str = "urn:scjson:pptx:baseline:1";
pub(super) const MAX_FILE: u64 = 32 * 1024 * 1024;
pub(super) const MAX_EXPANDED: u64 = 128 * 1024 * 1024;
pub(super) const MAX_ENTRIES: usize = 4096;

pub(super) type Result<T> = std::result::Result<T, String>;
pub(super) fn io<T, E: std::fmt::Display>(value: std::result::Result<T, E>) -> Result<T> {
    value.map_err(|error| error.to_string())
}
pub(super) fn fail<T>(code: &str, detail: &str) -> Result<T> {
    Err(if detail.is_empty() {
        code.to_owned()
    } else {
        format!("{code}: {detail}")
    })
}
pub(super) fn digest(data: &[u8]) -> String {
    ring::digest::digest(&ring::digest::SHA256, data)
        .as_ref()
        .iter()
        .map(|byte| format!("{byte:02X}"))
        .collect()
}
pub(super) fn encode(data: &[u8]) -> String {
    STANDARD.encode(data)
}
fn decode(text: &str) -> Result<Vec<u8>> {
    STANDARD
        .decode(text)
        .map_err(|_| "invalid-baseline: invalid base64".into())
}
pub(super) fn read_file(path: &Path, limit: u64) -> Result<Vec<u8>> {
    let mut result = Vec::new();
    io(io(File::open(path))?
        .take(limit + 1)
        .read_to_end(&mut result))?;
    if result.len() as u64 > limit {
        return fail("package-size", "");
    }
    Ok(result)
}

#[derive(Debug)]
pub(super) struct Element {
    pub name: String,
    namespace: Option<String>,
    attrs: Vec<(xml::name::OwnedName, String)>,
    pub children: Vec<Element>,
    pub text: String,
}
impl Element {
    pub fn is(&self, ns: &str, name: &str) -> bool {
        self.name == name && self.namespace.as_deref() == Some(ns)
    }
    pub fn attr(&self, name: &str) -> Option<&str> {
        self.at(None, name)
    }
    fn at(&self, ns: Option<&str>, name: &str) -> Option<&str> {
        self.attrs.iter().find_map(|(key, value)| {
            (key.namespace.as_deref() == ns && key.local_name == name).then_some(value.as_str())
        })
    }
    pub fn child(&self, ns: &str, name: &str) -> Option<&Element> {
        self.children.iter().find(|node| node.is(ns, name))
    }
    fn required(&self, ns: Option<&str>, name: &str) -> Result<&str> {
        self.at(ns, name)
            .ok_or_else(|| format!("invalid-package: missing {} {name}", self.name))
    }
}

fn xml(data: &[u8]) -> Result<Element> {
    let text = io(std::str::from_utf8(data))?;
    if text.contains("<!DOCTYPE") {
        return fail("document-type", "");
    }
    let (mut open, mut root, mut elements) = (Vec::<Element>::new(), None, 0);
    for event in EventReader::from_str(text) {
        match io(event)? {
            XmlEvent::StartElement {
                name, attributes, ..
            } => {
                elements += 1;
                if open.len() >= 128 || elements > 2_000_000 {
                    return fail("invalid-package", "XML structure exceeds limits");
                }
                open.push(Element {
                    name: name.local_name,
                    namespace: name.namespace,
                    attrs: attributes
                        .into_iter()
                        .map(|attr| (attr.name, attr.value))
                        .collect(),
                    children: Vec::new(),
                    text: String::new(),
                });
            }
            XmlEvent::Characters(text) | XmlEvent::CData(text) | XmlEvent::Whitespace(text) => {
                if let Some(node) = open.last_mut() {
                    node.text.push_str(&text);
                }
            }
            XmlEvent::EndElement { .. } => {
                let node = open
                    .pop()
                    .ok_or("invalid-package: unexpected closing element")?;
                if let Some(parent) = open.last_mut() {
                    parent.children.push(node);
                } else if root.replace(node).is_some() {
                    return fail("invalid-package", "multiple XML roots");
                }
            }
            _ => {}
        }
    }
    root.ok_or_else(|| "invalid-package: missing XML root".into())
}

struct Archive<'a> {
    zip: ZipArchive<Cursor<&'a [u8]>>,
    names: BTreeSet<String>,
}
impl<'a> Archive<'a> {
    fn open(data: &'a [u8]) -> Result<Self> {
        if data.len() as u64 > MAX_FILE {
            return fail("package-size", "");
        }
        let mut zip = io(ZipArchive::new(Cursor::new(data)))?;
        if zip.len() > MAX_ENTRIES {
            return fail("package-parts", "");
        }
        let (mut expanded, mut unique, mut names) = (0u64, BTreeSet::new(), BTreeSet::new());
        for index in 0..zip.len() {
            let part = io(zip.by_index(index))?;
            let name = part.name();
            expanded = expanded.saturating_add(part.size());
            if expanded > MAX_EXPANDED
                || !unique.insert(name.to_ascii_lowercase())
                || name.contains(['\\', ':', '\0'])
                || name.starts_with('/')
                || name.split('/').any(|piece| matches!(piece, "." | ".."))
            {
                return fail("package-parts", name);
            }
            names.insert(name.to_owned());
        }
        Ok(Self { zip, names })
    }

    fn element(&mut self, path: &str) -> Result<Element> {
        let part = self
            .zip
            .by_name(path)
            .map_err(|_| format!("missing-part: {path}"))?;
        let limit = part.size();
        let mut bytes = Vec::new();
        io(part.take(limit + 1).read_to_end(&mut bytes))?;
        if bytes.len() as u64 != limit {
            return fail("package-parts", path);
        }
        xml(&bytes)
    }

    fn relationships(&mut self, owner: &str) -> Result<BTreeMap<String, Relationship>> {
        let (folder, name) = owner.rsplit_once('/').unwrap_or(("", owner));
        let path = if folder.is_empty() {
            format!("_rels/{name}.rels")
        } else {
            format!("{folder}/_rels/{name}.rels")
        };
        let mut by_id = BTreeMap::new();
        if !self.names.contains(&path) {
            return Ok(by_id);
        }
        let root = self.element(&path)?;
        if !root.is(PK, "Relationships") {
            return fail("invalid-relationships", &path);
        }
        for item in root
            .children
            .iter()
            .filter(|node| node.is(PK, "Relationship"))
        {
            let id = item.required(None, "Id")?.to_owned();
            let relation = Relationship {
                kind: item.required(None, "Type")?.to_owned(),
                target: item.required(None, "Target")?.to_owned(),
                internal: item.attr("TargetMode").unwrap_or("Internal") == "Internal",
            };
            if by_id.insert(id, relation).is_some() {
                return fail("invalid-relationships", &path);
            }
        }
        Ok(by_id)
    }

    fn related(
        &self,
        owner: &str,
        rs: &BTreeMap<String, Relationship>,
        id: &str,
        kind: &str,
    ) -> Result<String> {
        let relation = rs
            .get(id)
            .filter(|item| item.internal && item.kind == format!("{R}/{kind}"))
            .ok_or_else(|| format!("invalid-relationship: {owner}:{id}"))?;
        let target = target_path(owner, &relation.target)?;
        if !self.names.contains(&target) {
            return fail("missing-part", &target);
        }
        Ok(target)
    }
}

struct Relationship {
    kind: String,
    target: String,
    internal: bool,
}

fn target_path(owner: &str, target: &str) -> Result<String> {
    if target.contains(['?', '#', ':', '\\']) || target.starts_with("//") {
        return fail("invalid-relationship-target", target);
    }
    let mut decoded = Vec::new();
    let mut input = target.as_bytes().iter().copied();
    while let Some(byte) = input.next() {
        if byte == b'%' {
            let hex = |value: Option<u8>| value.and_then(|v| (v as char).to_digit(16));
            let Some(high) = hex(input.next()) else {
                return fail("invalid-relationship-target", target);
            };
            let Some(low) = hex(input.next()) else {
                return fail("invalid-relationship-target", target);
            };
            decoded.push((high * 16 + low) as u8);
        } else {
            decoded.push(byte);
        }
    }
    let path = io(std::str::from_utf8(&decoded))?;
    if path.is_empty()
        || path.starts_with("//")
        || path.contains(['\\', ':'])
        || path.chars().any(|c| c.is_control())
    {
        return fail("invalid-relationship-target", target);
    }
    let mut parts: Vec<_> = if path.starts_with('/') {
        vec![]
    } else {
        owner
            .rsplit_once('/')
            .map_or_else(Vec::new, |(folder, _)| folder.split('/').collect())
    };
    for piece in path.split('/') {
        match piece {
            "" | "." => {}
            ".." if parts.pop().is_some() => {}
            ".." => return fail("invalid-relationship-target", target),
            name => parts.push(name),
        }
    }
    if parts.is_empty() {
        return fail("invalid-relationship-target", target);
    }
    Ok(parts.join("/"))
}

#[derive(Clone, Debug, Deserialize, Serialize)]
pub(super) struct Object {
    pub chart: String,
    pub view: String,
    pub sheet: String,
    pub role: String,
    pub host: Value,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub pair: Option<String>,
}
#[derive(Debug, Deserialize, Serialize)]
pub(super) struct Chart {
    pub id: String,
    pub encoding: String,
    pub scjson: String,
    pub digest: String,
}
#[derive(Debug, Deserialize, Serialize)]
pub(super) struct Manifest {
    pub version: u32,
    pub instance: String,
    pub scope: String,
    pub views: Vec<String>,
    pub roots: Vec<String>,
    pub charts: Vec<Chart>,
    pub objects: BTreeMap<String, Object>,
    pub pairs: BTreeMap<String, Vec<String>>,
    pub positions: Value,
    #[serde(default, skip_serializing_if = "Vec::is_empty")]
    pub omitted: Vec<String>,
}
pub(super) struct Baseline {
    pub manifest: Manifest,
    pub bytes: Vec<u8>,
    pub charts: BTreeMap<String, Vec<u8>>,
    pub checksum: String,
}

fn identifier(key: &str) -> bool {
    key.as_bytes()
        .first()
        .is_some_and(|byte| byte.is_ascii_digit() || byte.is_ascii_uppercase())
        && key.bytes().all(|byte| {
            byte.is_ascii_digit() || byte.is_ascii_uppercase() || b"_./:-".contains(&byte)
        })
}
pub(super) fn json_object(data: &[u8]) -> Result<Value> {
    let UniqueJson(parsed) = io(serde_json::from_slice(data))?;
    if !parsed.is_object() {
        return fail("invalid-baseline", "expected JSON object");
    }
    Ok(parsed)
}

struct UniqueJson(Value);

impl<'de> Deserialize<'de> for UniqueJson {
    fn deserialize<D: Deserializer<'de>>(deserializer: D) -> std::result::Result<Self, D::Error> {
        struct JsonVisitor;
        impl<'de> Visitor<'de> for JsonVisitor {
            type Value = UniqueJson;

            fn expecting(&self, out: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
                out.write_str("a valid JSON value with unique object members")
            }
            fn visit_bool<E: de::Error>(self, value: bool) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::from(value)))
            }
            fn visit_i64<E: de::Error>(self, value: i64) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::from(value)))
            }
            fn visit_u64<E: de::Error>(self, value: u64) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::from(value)))
            }
            fn visit_f64<E: de::Error>(self, value: f64) -> std::result::Result<Self::Value, E> {
                let value = serde_json::Number::from_f64(value)
                    .ok_or_else(|| E::custom("non-finite JSON number"))?;
                Ok(UniqueJson(Value::Number(value)))
            }
            fn visit_str<E: de::Error>(self, value: &str) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::from(value)))
            }
            fn visit_string<E: de::Error>(
                self,
                value: String,
            ) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::from(value)))
            }
            fn visit_unit<E: de::Error>(self) -> std::result::Result<Self::Value, E> {
                Ok(UniqueJson(Value::Null))
            }
            fn visit_seq<S: SeqAccess<'de>>(
                self,
                mut seq: S,
            ) -> std::result::Result<Self::Value, S::Error> {
                let mut elements = Vec::new();
                while let Some(UniqueJson(value)) = seq.next_element()? {
                    elements.push(value);
                }
                Ok(UniqueJson(Value::Array(elements)))
            }
            fn visit_map<M: MapAccess<'de>>(
                self,
                mut map: M,
            ) -> std::result::Result<Self::Value, M::Error> {
                let mut elements = serde_json::Map::new();
                while let Some((key, UniqueJson(value))) = map.next_entry::<String, UniqueJson>()? {
                    if elements.insert(key, value).is_some() {
                        return Err(de::Error::custom("duplicate JSON key"));
                    }
                }
                Ok(UniqueJson(Value::Object(elements)))
            }
        }
        deserializer.deserialize_any(JsonVisitor)
    }
}

impl Baseline {
    pub fn read(bytes: Vec<u8>) -> Result<Self> {
        if bytes.len() as u64 > MAX_EXPANDED {
            return fail("baseline-size", "");
        }
        let validated =
            json_object(&bytes).map_err(|error| format!("invalid-baseline: {error}"))?;
        let manifest: Manifest = serde_json::from_value(validated)
            .map_err(|error| format!("invalid-baseline: {error}"))?;
        let unique =
            |strings: &[String]| strings.iter().collect::<BTreeSet<_>>().len() == strings.len();
        if manifest.version != 1 {
            return fail("unsupported-manifest-version", "");
        }
        if uuid::Uuid::parse_str(&manifest.instance)
            .ok()
            .map(|id| id.to_string().to_ascii_uppercase())
            != Some(manifest.instance.clone())
            || !matches!(manifest.scope.as_str(), "complete" | "selected")
            || manifest.views.is_empty()
            || !unique(&manifest.views)
            || manifest
                .views
                .iter()
                .any(|view| !matches!(view.as_str(), "TABULAR" | "BUBBLE"))
            || manifest.roots.is_empty()
            || !unique(&manifest.roots)
            || !manifest.positions.is_object()
            || manifest.objects.is_empty()
            || !unique(&manifest.omitted)
            || (!manifest.omitted.is_empty() && manifest.scope != "selected")
            || manifest
                .omitted
                .iter()
                .any(|key| !manifest.objects.contains_key(key))
        {
            return fail("invalid-baseline", "invalid export inventory");
        }
        let mut charts = BTreeMap::new();
        for record in &manifest.charts {
            if record.id.is_empty() || charts.contains_key(&record.id) {
                return fail("invalid-baseline", "duplicate or empty chart ID");
            }
            if record.encoding != "base64" {
                return fail("unsupported-baseline-encoding", &record.id);
            }
            let data = decode(&record.scjson)?;
            if digest(&data) != record.digest {
                return fail("chart-digest-mismatch", &record.id);
            }
            json_object(&data)?;
            charts.insert(record.id.clone(), data);
        }
        if manifest.roots.iter().any(|id| !charts.contains_key(id)) {
            return fail("invalid-baseline", "unknown root chart");
        }
        for (key, object) in &manifest.objects {
            if !identifier(key)
                || !identifier(&object.role)
                || !identifier(&object.sheet)
                || !charts.contains_key(&object.chart)
                || !manifest.views.contains(&object.view)
                || !object.host.as_object().is_some_and(|host| !host.is_empty())
                || object.pair.as_ref().is_some_and(|pair| {
                    !manifest
                        .pairs
                        .get(pair)
                        .is_some_and(|members| members.contains(key))
                })
            {
                return fail("invalid-baseline", key);
            }
        }
        for (pair, members) in &manifest.pairs {
            if !identifier(pair) || members.len() != 2 || members[0] == members[1] {
                return fail("invalid-baseline", pair);
            }
            let one = manifest
                .objects
                .get(&members[0])
                .ok_or("unknown pair member")?;
            let two = manifest
                .objects
                .get(&members[1])
                .ok_or("unknown pair member")?;
            if one.chart != two.chart
                || one.view != two.view
                || one.sheet == two.sheet
                || one.pair.as_ref() != Some(pair)
                || two.pair.as_ref() != Some(pair)
                || !matches!(
                    (one.role.as_str(), two.role.as_str()),
                    ("INPUT", "OUTPUT") | ("OUTPUT", "INPUT")
                )
            {
                return fail("invalid-baseline", pair);
            }
        }
        Ok(Self {
            manifest,
            checksum: digest(&bytes),
            charts,
            bytes,
        })
    }

    pub fn tags(&self, key: &str) -> Result<BTreeMap<String, String>> {
        let object = self
            .manifest
            .objects
            .get(key)
            .ok_or_else(|| format!("unknown-object: {key}"))?;
        let mut tags: BTreeMap<_, _> = [
            ("SCJSON_INSTANCE", self.manifest.instance.as_str()),
            ("SCJSON_BASELINE", &self.checksum),
            ("SCJSON_OBJECT", key),
            ("SCJSON_SHEET", &object.sheet),
            ("SCJSON_ROLE", &object.role),
            ("SCJSON_VIEW", &object.view),
        ]
        .into_iter()
        .map(|(name, value)| (name.to_owned(), value.to_owned()))
        .collect();
        if let Some(pair) = &object.pair {
            tags.insert("SCJSON_PAIR".into(), pair.clone());
        }
        Ok(tags)
    }
}

pub(super) struct Binding {
    pub key: String,
    pub slide: String,
    pub path: Vec<usize>,
}
pub(super) struct Inspection {
    pub baseline: Baseline,
    pub scope: String,
    pub attached: bool,
    pub bindings: Vec<Binding>,
    pub slides: BTreeMap<String, Element>,
}

fn bind(
    package: &mut Archive<'_>,
    baseline: &Baseline,
    slide: &str,
    relations: &BTreeMap<String, Relationship>,
    shape: &Element,
) -> Result<Option<String>> {
    let Some((properties, tag_ref)) = shape.children.iter().find_map(|node| {
        let tag = node
            .child(P, "nvPr")?
            .child(P, "custDataLst")?
            .child(P, "tags")?;
        Some((node, tag))
    }) else {
        return Ok(None);
    };
    let tag_part = package.related(slide, relations, tag_ref.required(Some(R), "id")?, "tags")?;
    let root = package.element(&tag_part)?;
    let mut tags = BTreeMap::new();
    for node in root.children.iter().filter(|item| item.is(P, "tag")) {
        let name = node.required(None, "name")?;
        if name.starts_with("SCJSON_")
            && tags
                .insert(name.to_owned(), node.required(None, "val")?.to_owned())
                .is_some()
        {
            return fail("object-identity-mismatch", slide);
        }
    }
    if tags.is_empty() {
        return Ok(None);
    }
    let key = tags.get("SCJSON_OBJECT").map(String::as_str).unwrap_or("");
    if tags.get("SCJSON_INSTANCE") != Some(&baseline.manifest.instance) {
        return fail("export-instance-mismatch", key);
    }
    if tags.get("SCJSON_BASELINE") != Some(&baseline.checksum) {
        return fail("baseline-digest-mismatch", key);
    }
    if tags != baseline.tags(key)? {
        return fail("object-identity-mismatch", key);
    }
    if properties
        .child(P, "cNvPr")
        .and_then(|node| node.attr("id"))
        .is_none()
    {
        return fail("missing-shape-id", key);
    }
    Ok(Some(key.to_owned()))
}

pub(super) fn inspect(
    data: &[u8],
    matching: Option<Baseline>,
    selected: &[String],
) -> Result<Inspection> {
    let mut package = Archive::open(data)?;
    let root_rels = package.relationships("")?;
    let offices: Vec<_> = root_rels
        .iter()
        .filter(|(_, item)| item.kind == format!("{R}/officeDocument"))
        .collect();
    if offices.len() != 1 {
        return fail("missing-presentation", "");
    }
    let owner = package.related("", &root_rels, offices[0].0, "officeDocument")?;
    let root = package.element(&owner)?;
    if !root.is(P, "presentation") {
        return fail("missing-presentation", &owner);
    }
    let relations = package.relationships(&owner)?;
    let mut attached = None;
    if let Some(list) = root.child(P, "custDataLst") {
        for node in list.children.iter().filter(|item| item.is(P, "custData")) {
            let path = package.related(
                &owner,
                &relations,
                node.required(Some(R), "id")?,
                "customXml",
            )?;
            let tree = package.element(&path)?;
            if !tree.is(NS, "baseline") {
                continue;
            }
            if attached.is_some() {
                return fail("multiple-baselines", "");
            }
            if tree.attr("version") != Some("1")
                || tree.attr("encoding") != Some("base64")
                || !tree.children.is_empty()
            {
                return fail("unsupported-baseline-version", "");
            }
            let bytes = decode(&tree.text)?;
            if tree.attr("sha256") != Some(digest(&bytes).as_str()) {
                return fail("baseline-digest-mismatch", "");
            }
            attached = Some(Baseline::read(bytes)?);
        }
    }
    if let (Some(main), Some(other)) = (&attached, &matching) {
        if main.bytes != other.bytes {
            return fail("baseline-digest-mismatch", "");
        }
    }
    let saved = attached.is_some();
    if !saved && (matching.is_none() || selected.is_empty()) {
        return fail("matching-baseline-required", "");
    }
    let baseline = attached.or(matching).ok_or("matching-baseline-required")?;
    let (mut bindings, mut slides, mut keys, mut sheets) = (
        Vec::new(),
        BTreeMap::new(),
        BTreeSet::new(),
        BTreeMap::new(),
    );
    if let Some(list) = root.child(P, "sldIdLst") {
        for node in list.children.iter().filter(|item| item.is(P, "sldId")) {
            let slide =
                package.related(&owner, &relations, node.required(Some(R), "id")?, "slide")?;
            if slides.contains_key(&slide) {
                return fail("invalid-package", "duplicate slide relationship");
            }
            let tree = package.element(&slide)?;
            let slide_rels = package.relationships(&slide)?;
            let mut stack = vec![(&tree, Vec::new())];
            while let Some((shape, path)) = stack.pop() {
                let is_shape = ["grpSp", "sp", "graphicFrame", "pic", "cxnSp"]
                    .iter()
                    .any(|name| shape.is(P, name));
                if is_shape {
                    if let Some(key) = bind(&mut package, &baseline, &slide, &slide_rels, shape)? {
                        if !keys.insert(key.clone()) {
                            return fail("duplicate-object", &key);
                        }
                        let object = &baseline.manifest.objects[&key];
                        let sheet = (
                            object.chart.clone(),
                            object.view.clone(),
                            object.sheet.clone(),
                        );
                        if sheets.entry(sheet).or_insert_with(|| slide.clone()) != &slide {
                            return fail("split-sheet", &object.sheet);
                        }
                        bindings.push(Binding {
                            key,
                            slide: slide.clone(),
                            path: path.clone(),
                        });
                    }
                }
                for (index, child) in shape.children.iter().enumerate().rev() {
                    if [
                        "cSld",
                        "spTree",
                        "grpSp",
                        "sp",
                        "graphicFrame",
                        "pic",
                        "cxnSp",
                    ]
                    .iter()
                    .any(|name| child.is(P, name))
                    {
                        let mut next = path.clone();
                        next.push(index);
                        stack.push((child, next));
                    }
                }
            }
            slides.insert(slide, tree);
        }
    }
    let available: BTreeSet<_> = baseline
        .manifest
        .objects
        .keys()
        .filter(|key| !baseline.manifest.omitted.contains(key))
        .cloned()
        .collect();
    let requested = if selected.is_empty() {
        available.clone()
    } else {
        selected.iter().cloned().collect()
    };
    if !requested.is_subset(&available) || keys != requested {
        return fail("requested-scope-mismatch", "");
    }
    let scope = if selected.is_empty() {
        baseline.manifest.scope.clone()
    } else {
        "selected".into()
    };
    Ok(Inspection {
        baseline,
        attached: saved,
        scope,
        bindings,
        slides,
    })
}
