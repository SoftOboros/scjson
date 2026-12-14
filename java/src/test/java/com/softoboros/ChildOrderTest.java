/*
Agent Name: converter-order
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
package com.softobros;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import org.junit.jupiter.api.Test;

class ChildOrderTest {
    @Test
    void restoresNestedOccurrencesAndMarkers() throws Exception {
        String source = "<scxml><parallel><parallel id='p'/><state id='s'/></parallel><final/><state><onentry><if cond='a'><raise event='a'/><elseif cond='b'/><log/><elseif cond='c'/><else/><raise event='z'/></if></onentry></state></scxml>";
        String json = ScjsonConverter.xmlToJson(source);
        var root = new ObjectMapper().readTree(json);
        assertEquals("[\"parallel\",\"final\",\"state\"]", root.get("state_order").toString());
        assertEquals("[\"parallel\",\"state\"]", root.at("/parallel/0/region_order").toString());
        var branch = root.at("/state/0/onentry/0/if_value/0");
        assertEquals(2, branch.get("elseif").size());
        assertEquals("[\"raise\",\"elseif\",\"log\",\"elseif\",\"else\",\"raise\"]",
                branch.get("execution_order").toString());
        String xml = ScjsonConverter.jsonToXml(json);
        assertFalse(xml.contains("_order"));
        assertEquals(root, new ObjectMapper().readTree(ScjsonConverter.xmlToJson(xml)));
    }

    @Test
    void usesLegacyGroupsAndRespectsExplicitOrder() {
        String groups = "\"final\":[{}],\"state\":[{\"id\":\"s\"}]";
        String legacy = ScjsonConverter.jsonToXml("{" + groups + "}");
        assertTrue(legacy.indexOf("<state") < legacy.indexOf("<final"));
        String xml = ScjsonConverter.jsonToXml("{" + groups + ",\"state_order\":[\"final\",\"state\"]}");
        assertTrue(xml.indexOf("<final") < xml.indexOf("<state"));
        assertFalse(ScjsonConverter.jsonToXml("{\"state_order\":[]}").contains("_order"));
    }

    @Test
    void rejectsBadOrdersBeforePruning() {
        for (String bad : List.of(
                "{\"state_order\":null}",
                "{\"state_order\":\"\"}",
                "{\"state_order\":[null]}",
                "{\"region_order\":[]}",
                "{\"state_order\":[\"other\"]}",
                "{\"state_order\":[],\"state\":[{}]}",
                "{\"state_order\":[\"final\",\"final\"],\"final\":[{}]}",
                "{\"parallel\":[{\"region_order\":[\"final\"],\"final\":[{}]}]}",
                "{\"onentry\":[{\"execution_order\":[\"else\"],\"else_value\":{}}]}",
                "{\"if_value\":[{\"execution_order\":[\"else\",\"elseif\"],\"else_value\":{},\"elseif\":{}}]}",
                "{\"if_value\":[{\"else_value\":[{},{}]}]}")) {
            assertThrows(ScjsonConversionException.class, () -> ScjsonConverter.jsonToXml(bad), bad);
        }
    }
}
