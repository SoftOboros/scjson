/**
 * Agent Name: java-send-delay-tests
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */
package com.softobros;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import java.io.StringReader;
import javax.xml.parsers.DocumentBuilderFactory;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.w3c.dom.Element;
import org.xml.sax.InputSource;

import static org.junit.jupiter.api.Assertions.*;

/** Verify send delay presence independently of runtime defaults. */
class SendDelayTest {
    private static final ObjectMapper JSON = new ObjectMapper();

    private JsonNode convert(String body) throws Exception {
        String xml = "<scxml xmlns='http://www.w3.org/2005/07/scxml' version='1.0'>"
                + "<state id='s'>" + body + "</state></scxml>";
        return JSON.readTree(ScjsonConverter.xmlToJson(xml));
    }

    @Test
    void omitsOnlyTheDefaultProcessorAlias() throws Exception {
        JsonNode chart = convert("<onentry><send type='scxml'/><send typeexpr='p'/><send type='x-host'/>"
                + "<assign location='v' type='replacechildren'/></onentry>"
                + "<invoke type='scxml'/><invoke typeexpr='q'/><invoke type='urn:processor'/>");
        String xml = ScjsonConverter.jsonToXml(chart.toString());
        var doc = DocumentBuilderFactory.newInstance().newDocumentBuilder()
                .parse(new InputSource(new StringReader(xml)));
        for (String kind : new String[] {"send", "invoke"}) {
            var actions = doc.getElementsByTagName(kind);
            assertEquals(3, actions.getLength());
            assertFalse(((Element) actions.item(0)).hasAttribute("type"));
            assertFalse(((Element) actions.item(1)).hasAttribute("type"));
            assertEquals(kind.equals("send") ? "p" : "q", ((Element) actions.item(1)).getAttribute("typeexpr"));
            assertEquals(kind.equals("send") ? "x-host" : "urn:processor",
                    ((Element) actions.item(2)).getAttribute("type"));
        }
        assertEquals("replacechildren", ((Element) doc.getElementsByTagName("assign").item(0)).getAttribute("type"));
    }

    private ObjectNode send(JsonNode chart) {
        JsonNode sends = chart.findValue("send");
        assertEquals(1, sends.size());
        return (ObjectNode) sends.get(0);
    }

    private Element exported(JsonNode chart) throws Exception {
        String xml = ScjsonConverter.jsonToXml(chart.toString());
        var doc = DocumentBuilderFactory.newInstance().newDocumentBuilder()
                .parse(new InputSource(new StringReader(xml)));
        var sends = doc.getElementsByTagName("send");
        assertEquals(1, sends.getLength());
        return (Element) sends.item(0);
    }

    @ParameterizedTest
    @ValueSource(strings = {"<onentry>%s</onentry>", "<onexit>%s</onexit>",
            "<transition event='go'>%s</transition>",
            "<onentry><if cond='true'>%s</if></onentry>",
            "<onentry><foreach array='items' item='i'>%s</foreach></onentry>"})
    void absentAcrossPositions(String wrapper) throws Exception {
        JsonNode chart = convert(wrapper.formatted("<send event='e'/>"));
        assertEquals("e", send(chart).get("event").textValue());
        assertFalse(send(chart).has("delay"));
        assertFalse(exported(chart).hasAttribute("delay"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"eventexpr=name", "target=#_internal", "target=_internal", "delayexpr=timer"})
    void attributesDoNotImplyDelay(String pair) throws Exception {
        String[] parts = pair.split("=");
        String event = parts[0].equals("eventexpr") ? "" : "event='e' ";
        JsonNode chart = convert("<onentry><send " + event + parts[0] + "='" + parts[1] + "'/></onentry>");
        assertEquals(parts[1], send(chart).get(parts[0]).textValue());
        assertFalse(send(chart).has("delay"));
        Element xml = exported(chart);
        assertEquals(parts[1], xml.getAttribute(parts[0]));
        assertFalse(xml.hasAttribute("delay"));
    }

    @ParameterizedTest
    @ValueSource(strings = {"0s", "2s", "500ms", "", "  "})
    void authoredStringIsExact(String value) throws Exception {
        JsonNode chart = convert("<onentry><send event='e' delay='" + value + "'/></onentry>");
        assertEquals(value, send(chart).get("delay").textValue());
        Element xml = exported(chart);
        assertTrue(xml.hasAttribute("delay"));
        assertEquals(value, xml.getAttribute("delay"));
    }

    @Test
    void nullExportsAsAbsent() throws Exception {
        JsonNode chart = convert("<onentry><send event='e'/></onentry>");
        send(chart).putNull("delay");
        assertFalse(exported(chart).hasAttribute("delay"));
    }
}
