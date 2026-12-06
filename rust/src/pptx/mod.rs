//! Agent Name: rust-pptx-cli
//!
//! Part of the scjson project.
//! Developed by Softoboros Technology Inc.
//! Licensed under the BSD 1-Clause License.
//!
//! Native PowerPoint interchange commands.

mod layout;
mod package;
mod render;
use clap::{Subcommand, ValueEnum};
use package::{fail, io, json_object, read_file, Baseline, Result, MAX_EXPANDED, MAX_FILE};
use serde_json::json;
use std::collections::BTreeSet;
use std::fs::{self, OpenOptions};
use std::io::Write;
use std::path::{Path, PathBuf};

#[derive(Clone, Copy, ValueEnum)]
pub(crate) enum View {
    Tabular,
    Bubble,
    Both,
}

#[derive(Subcommand)]
pub(crate) enum Command {
    /// Render editable statechart slides and embed the canonical baseline.
    Export {
        source: PathBuf,
        #[arg(long, value_enum, default_value = "both")]
        view: View,
        #[arg(short, long)]
        output: PathBuf,
        #[arg(long)]
        baseline_out: Option<PathBuf>,
    },
    /// Recover the chart and review native layout observations.
    Import {
        source: PathBuf,
        #[arg(short, long)]
        output: Option<PathBuf>,
        #[arg(long)]
        review: Option<PathBuf>,
        #[arg(long, conflicts_with = "accept_all")]
        accept: Vec<usize>,
        #[arg(long)]
        accept_all: bool,
        #[arg(long)]
        baseline: Option<PathBuf>,
        #[arg(long)]
        select: Vec<String>,
        #[arg(long)]
        current: Option<PathBuf>,
    },
}

fn resolved(path: &Path) -> Result<PathBuf> {
    if path.exists() {
        return io(fs::canonicalize(path));
    }
    let parent = path
        .parent()
        .filter(|candidate| !candidate.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    Ok(io(fs::canonicalize(parent))?.join(path.file_name().ok_or("invalid output path")?))
}

fn distinct(paths: impl IntoIterator<Item = PathBuf>) -> Result<()> {
    let mut observed = BTreeSet::new();
    for path in paths {
        let target = resolved(&path)?;
        #[cfg(windows)]
        let target = target.to_string_lossy().to_lowercase();
        if !observed.insert(target) {
            return fail("invalid-output", "Input and output paths must be distinct.");
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;
    use package::{inspect, json_object};
    use serde_json::Value;
    use std::io::{Cursor, Read, Write};
    use zip::{write::FileOptions, ZipArchive, ZipWriter};

    const NESTED: &[u8] = br#"{
      "state": [{"id":"Working","state":[{"id":"Ready","other_attributes":{"POSITION_X":"210.125","position_y":"132"},"transition":[
        {"event":"go","target":["Done"],"other_attributes":{"vendorID":"A","vendorId":"B","transition_drawing":"{\"version\":1,\"branches\":[{\"target\":\"Done\",\"outgoing\":{\"sheet\":\"Working\",\"label\":{\"x\":481,\"y\":89},\"path\":{\"from\":\"free\",\"to\":\"tag\",\"start\":{\"x\":388,\"y\":164},\"segments\":[{\"kind\":\"line\",\"end\":{\"x\":453,\"y\":164}},{\"kind\":\"cubic\",\"first\":{\"x\":510,\"y\":87},\"second\":{\"x\":590,\"y\":218},\"end\":{\"x\":640,\"y\":157.5}}]}},\"incoming\":{\"sheet\":null}}]}"}},{"event":"again"}]}]}],
      "final":[{"id":"Done"}],"initial":["Working"],"version":1.0,"state_order":["state","final"]
    }"#;

    fn clean(original: &Value, data: &[u8]) -> bool {
        let imported = inspect(data, None, &[]).unwrap();
        let report = layout::review(&imported, "CHART", original, original).unwrap();
        report.changes.is_empty() && report.diagnostics.is_empty()
    }

    #[test]
    fn round_trips_exact_chart_and_uses_paired_bubble_navigation() {
        let expected = json_object(NESTED).unwrap();
        for (view, pairs) in [(View::Tabular, 0), (View::Bubble, 1), (View::Both, 1)] {
            let rendered = render::export(NESTED, view).unwrap();
            let imported = inspect(&rendered.data, None, &[]).unwrap();
            assert_eq!(imported.baseline.charts["CHART"], NESTED);
            assert_eq!(imported.baseline.manifest.pairs.len(), pairs);
            assert!(clean(&expected, &rendered.data));
        }
    }

    fn edit_table(deck: &[u8], new_x: &str) -> Vec<u8> {
        let mut zip = ZipArchive::new(Cursor::new(deck)).unwrap();
        let mut writer = ZipWriter::new(Cursor::new(Vec::<u8>::new()));
        for index in 0..zip.len() {
            let mut part = zip.by_index(index).unwrap();
            let name = part.name().to_string();
            let mut data = Vec::new();
            part.read_to_end(&mut data).unwrap();
            if name == "ppt/slides/slide1.xml" {
                let xml = String::from_utf8(data).unwrap();
                assert_eq!(xml.matches("<a:t>210.125</a:t>").count(), 1);
                data = xml
                    .replace("<a:t>210.125</a:t>", &format!("<a:t>{new_x}</a:t>"))
                    .into_bytes();
            }
            writer.start_file(name, FileOptions::default()).unwrap();
            writer.write_all(&data).unwrap();
        }
        writer.finish().unwrap().into_inner()
    }

    #[test]
    fn applies_one_table_coordinate_without_recasing_chart_extensions() {
        let original = json_object(NESTED).unwrap();
        let rendered = render::export(NESTED, View::Both).unwrap();
        let edited = edit_table(&rendered.data, "225.25");
        let package = inspect(&edited, None, &[]).unwrap();
        let report = layout::review(&package, "CHART", &original, &original).unwrap();
        assert!(report.diagnostics.is_empty());
        assert_eq!(report.changes.len(), 1);
        let mut chart = original.clone();
        report.apply(&BTreeSet::from([1]), &mut chart).unwrap();
        let mut expected = original;
        expected["state"][0]["state"][0]["other_attributes"]["POSITION_X"] = json!("225.25");
        assert_eq!(chart, expected);
        let reexport = render::export(&serde_json::to_vec(&chart).unwrap(), View::Bubble).unwrap();
        assert!(clean(&chart, &reexport.data));
    }

    #[test]
    fn refuses_duplicate_chart_keys_before_rendering() {
        assert!(render::export(br#"{"state":[],"state":[]}"#, View::Both).is_err());
    }
}

fn write_file(path: &Path, bytes: &[u8]) -> Result<()> {
    let parent = path
        .parent()
        .filter(|candidate| !candidate.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));
    let scratch = parent.join(format!(".scjson-{}.tmp", uuid::Uuid::new_v4()));
    let result = (|| {
        let mut output = io(OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&scratch))?;
        io(output.write_all(bytes))?;
        drop(output);
        io(fs::rename(&scratch, path))
    })();
    if result.is_err() {
        let _ = fs::remove_file(scratch);
    }
    result
}

impl Command {
    pub(crate) fn run(self) -> Result<()> {
        match self {
            Self::Export {
                source,
                view,
                output,
                baseline_out,
            } => {
                distinct(
                    [
                        Some(source.clone()),
                        Some(output.clone()),
                        baseline_out.clone(),
                    ]
                    .into_iter()
                    .flatten(),
                )?;
                let rendered = render::export(&read_file(&source, MAX_EXPANDED)?, view)?;
                write_file(&output, &rendered.data)?;
                if let Some(path) = baseline_out {
                    write_file(&path, &rendered.baseline)?;
                }
                for diagnostic in rendered.diagnostics {
                    eprintln!("{diagnostic}");
                }
                Ok(())
            }
            Self::Import {
                source,
                output,
                review,
                accept,
                accept_all,
                baseline,
                select,
                current,
            } => {
                if output.is_none() && review.is_none() {
                    return fail("invalid-output", "Choose --output or --review.");
                }
                if output.is_none() && (!accept.is_empty() || accept_all) {
                    return fail("invalid-output", "Accepting edits requires --output.");
                }
                distinct(
                    [
                        Some(source.clone()),
                        output.clone(),
                        review.clone(),
                        baseline.clone(),
                        current.clone(),
                    ]
                    .into_iter()
                    .flatten(),
                )?;
                let matching = baseline
                    .map(|path| Baseline::read(read_file(&path, MAX_EXPANDED)?))
                    .transpose()?;
                let deck = package::inspect(&read_file(&source, MAX_FILE)?, matching, &select)?;
                let [root] = deck.baseline.manifest.roots.as_slice() else {
                    return fail("invalid-baseline", "The CLI requires a single root chart.");
                };
                if !deck.attached && current.is_none() {
                    return fail("fragment-current-required", "");
                }
                let original_bytes = &deck.baseline.charts[root];
                let original = json_object(original_bytes)?;
                let current_bytes = match current {
                    Some(path) => read_file(&path, MAX_EXPANDED)?,
                    None => original_bytes.clone(),
                };
                let mut chart = json_object(&current_bytes)?;
                let outcome = layout::review(&deck, root, &original, &chart)?;
                let selected: BTreeSet<_> = if accept_all {
                    (1..=outcome.changes.len()).collect()
                } else {
                    accept.into_iter().collect()
                };
                if selected
                    .iter()
                    .any(|id| *id == 0 || *id > outcome.changes.len())
                {
                    return fail(
                        "invalid-selection",
                        "The selected change is absent from this review.",
                    );
                }
                outcome.apply(&selected, &mut chart)?;
                if let Some(path) = review {
                    let mut report = io(serde_json::to_value(&outcome))?;
                    report["scope"] = json!(deck.scope);
                    report["views"] = json!(deck.baseline.manifest.views);
                    write_file(&path, &io(serde_json::to_vec_pretty(&report))?)?;
                }
                if let Some(path) = output {
                    if selected.is_empty() {
                        write_file(&path, &current_bytes)?;
                    } else {
                        write_file(&path, &io(serde_json::to_vec_pretty(&chart))?)?;
                    }
                }
                for diagnostic in outcome.diagnostics {
                    eprintln!("{diagnostic}");
                }
                Ok(())
            }
        }
    }
}
