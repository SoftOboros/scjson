//! Agent Name: rust-embedded-comments
//! Part of the scjson project.
//! Developed by Softoboros Technology Inc.
//! Licensed under the BSD 1-Clause License.
//!
//! Verify CONV-F comment ownership across embedded chart boundaries.

use scjson::{json_to_xml, xml_to_json};
use serde_json::{json, Value};
use xmltree::{Element, XMLNode};

fn comments(parent: &Element) -> Vec<&str> {
    parent
        .children
        .iter()
        .filter_map(|node| match node {
            XMLNode::Comment(body) => Some(body.trim()),
            _ => None,
        })
        .collect()
}

#[test]
fn embedded_comments_belong_to_their_own_elements() {
    let source = r#"<scxml xmlns="http://www.w3.org/2005/07/scxml" version="1.0">
        <state id="s"><invoke><content>
            <!--first--><!--second--><scxml version="1.0">
                <!--inside--><final id="f"/><!--trailing-->
            </scxml><!--wrapper-->
        </content></invoke></state>
    </scxml>"#;
    for omit in [true, false] {
        let wire: Value = serde_json::from_str(&xml_to_json(source, omit).unwrap()).unwrap();
        let wrapper = &wire["state"][0]["invoke"][0]["content"][0];
        let nested = &wrapper["content"][0];
        assert_eq!(wrapper["help_text"], json!(["wrapper"]));
        assert_eq!(nested["help_text"], json!(["first", "second", "trailing"]));
        assert_eq!(nested["final"][0]["help_text"], json!(["inside"]));

        let xml = json_to_xml(&wire.to_string()).unwrap();
        let root = Element::parse(xml.as_bytes()).unwrap();
        let state = root.get_child("state").unwrap();
        let invoke = state.get_child("invoke").unwrap();
        let content = invoke.get_child("content").unwrap();
        let chart = content.get_child("scxml").unwrap();
        assert_eq!(comments(invoke), vec!["wrapper"]);
        assert_eq!(comments(content), vec!["first", "second", "trailing"]);
        assert_eq!(comments(chart), vec!["inside"]);
        let back: Value = serde_json::from_str(&xml_to_json(&xml, omit).unwrap()).unwrap();
        assert_eq!(back, wire);
    }
}

#[test]
fn foreign_sibling_ends_a_comment_run_in_an_inline_chart() {
    let source = r#"<scxml xmlns="http://www.w3.org/2005/07/scxml" xmlns:x="urn:test">
        <state><invoke><content><scxml>
            <!--before--><x:scxml/><!--real--><final id="f"/>
        </scxml></content></invoke></state>
    </scxml>"#;
    let wire: Value = serde_json::from_str(&xml_to_json(source, true).unwrap()).unwrap();
    let nested = &wire["state"][0]["invoke"][0]["content"][0]["content"][0];
    assert_eq!(nested["help_text"], json!(["before"]));
    assert_eq!(nested["final"][0]["help_text"], json!(["real"]));
}

#[test]
fn embedded_multiline_comments_keep_relative_indent_and_trailing_spaces() {
    let source = concat!(
        "<scxml><state id=\"s\"><invoke><content>",
        "<!-- first  \n      last.  --><scxml>",
        "<!-- final\n   detail   --><final id=\"f\"/>",
        "</scxml><!-- wrapper\n   detail   -->",
        "</content></invoke></state></scxml>",
    );
    let mut xml = source.to_string();
    for _ in 0..2 {
        let wire: Value = serde_json::from_str(&xml_to_json(&xml, true).unwrap()).unwrap();
        let wrapper = &wire["state"][0]["invoke"][0]["content"][0];
        let nested = &wrapper["content"][0];
        assert_eq!(wrapper["help_text"], json!(["wrapper\n  detail"]));
        assert_eq!(nested["help_text"], json!(["first  \n     last.  "]));
        assert_eq!(nested["final"][0]["help_text"], json!(["final\n  detail   "]));
        xml = json_to_xml(&wire.to_string()).unwrap();
    }
}

#[test]
fn source_data_and_extension_bodies_remain_opaque_in_a_nested_machine() {
    let source = r#"<scxml xmlns="http://www.w3.org/2005/07/scxml" xmlns:x="urn:test">
        <state><invoke><content>
            <scxml><datamodel><data id="n">42<!--data-hidden--></data></datamodel>
                <!--script-doc--><script>run()<!--source-hidden--></script>
                <x:scxml><!--extension-hidden--><x:state/></x:scxml>
                <!--real--><final id="f"/>
            </scxml>
        </content></invoke></state>
    </scxml>"#;
    let wire = xml_to_json(source, true).unwrap();
    let root: Value = serde_json::from_str(&wire).unwrap();
    let nested = &root["state"][0]["invoke"][0]["content"][0]["content"][0];
    assert_eq!(nested["script"][0]["help_text"], json!(["script-doc"]));
    assert_eq!(nested["final"][0]["help_text"], json!(["real"]));
    assert!(!wire.contains("-hidden"));
}
