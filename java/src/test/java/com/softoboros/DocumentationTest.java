/*
Agent Name: converter-documentation
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
package com.softobros;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.StringReader;
import javax.xml.parsers.DocumentBuilderFactory;
import org.junit.jupiter.api.Test;
import org.xml.sax.InputSource;

import static org.junit.jupiter.api.Assertions.*;

class DocumentationTest {
    @Test
    void preservesCommentsOnRepeatedOccurrences() throws Exception {
        String json = ScjsonConverter.xmlToJson("<!--root--><scxml><!-- first --><!--second--><state id=\"s\"><!-- a --><onentry><!-- b --><log/><raise event=\"next\"/><!-- c --><log/></onentry><!-- tail --></state><script><!--ignore-->run()</script></scxml><!--after-->");
        var root = new ObjectMapper().readTree(json);
        assertEquals("[\"root\",\"after\"]", root.get("help_text").toString());
        assertEquals("[\"first\",\"second\",\"tail\"]", root.at("/state/0/help_text").toString());
        assertEquals("c", root.at("/state/0/onentry/0/log/1/help_text/0").asText());
        assertFalse(json.contains("ignore"));
        String xml = ScjsonConverter.jsonToXml(json);
        assertFalse(xml.contains("help_text"));
        assertEquals(8, xml.split("<!--").length - 1);
    }

    @Test
    void validatesAndRepairsComments() {
        for (String invalid : new String[]{"null", "[null]", "\"bad\""}) {
            assertThrows(ScjsonConversionException.class,
                    () -> ScjsonConverter.jsonToXml("{\"help_text\":" + invalid + "}"));
        }
        String xml = ScjsonConverter.jsonToXml("{\"help_text\":[\"a--b-\"]}");
        assertTrue(xml.contains("<!--a- -b- -->"));
    }

    @Test
    void preservesUnresolvedIncludesAndFallback() throws Exception {
        String json = ScjsonConverter.xmlToJson("<scxml xmlns=\"http://www.w3.org/2005/07/scxml\" xmlns:i=\"http://www.w3.org/2001/XInclude\"><i:include href=\"missing.xml\"><i:fallback><state id=\"f\"/></i:fallback></i:include><i:include href=\"second.xml\"/></scxml>");
        String uri = "http://www.w3.org/2001/XInclude";
        assertEquals("{" + uri + "}include", new ObjectMapper().readTree(json).at("/other_element/0/qname").asText());
        var factory = DocumentBuilderFactory.newInstance();
        factory.setNamespaceAware(true);
        var doc = factory.newDocumentBuilder().parse(new InputSource(new StringReader(ScjsonConverter.jsonToXml(json))));
        assertEquals(2, doc.getElementsByTagNameNS(uri, "include").getLength());
        assertEquals(1, doc.getElementsByTagNameNS(uri, "fallback").getLength());
        assertEquals(1, doc.getElementsByTagNameNS(ChildOrder.NS, "state").getLength());
    }
}
