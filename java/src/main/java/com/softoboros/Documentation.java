/*
Agent Name: converter-documentation
Part of the scjson project.
Developed by Softoboros Technology Inc.
Licensed under the BSD 1-Clause License.
*/
package com.softobros;

import java.util.ArrayList;
import java.util.List;
import org.w3c.dom.Comment;
import org.w3c.dom.Element;
import org.w3c.dom.Node;

/** Keep XML comment ownership independent of structural and executable order. */
final class Documentation {
    private Documentation() {}

    private static int indent(String line) {
        int n = 0;
        while (n < line.length() && (line.charAt(n) == ' ' || line.charAt(n) == '\t')) n++;
        return n;
    }

    private static String repair(String body) {
        if (!body.contains("\n")) return body.strip();
        var lines = body.lines().toList();
        int start = 0, end = lines.size();
        while (start < end && lines.get(start).isBlank()) start++;
        while (end > start && lines.get(end - 1).isBlank()) end--;
        var block = lines.subList(start, end);
        int margin = block.stream().filter(s -> !s.isBlank()).mapToInt(Documentation::indent).min().orElse(0);
        return String.join("\n", block.stream().map(s -> s.length() < margin ? s : s.substring(margin)).toList());
    }

    static List<String> topLevel(Element root) {
        List<String> entries = new ArrayList<>();
        for (Node n = root.getParentNode().getFirstChild(); n != null; n = n.getNextSibling()) {
            if (n instanceof Comment comment && !comment.getData().isBlank()) entries.add(repair(comment.getData()));
        }
        return entries;
    }

    static void collect(Node node, List<String> pending) {
        if (node instanceof Comment comment && !comment.getData().isBlank()) pending.add(repair(comment.getData()));
    }

    static void defer(Element element, Object value) {
        if (!(value instanceof List<?> entries) || entries.stream().anyMatch(e -> !(e instanceof String))) {
            throw new ScjsonConversionException("help_text must be a string array");
        }
        element.setUserData("help_text", entries, null);
    }

    static void emit(Element element) {
        if (element.getUserData("help_text") instanceof List<?> entries) {
            for (Object entry : entries) {
                String safe = (String) entry;
                if (safe.isBlank()) continue;
                while (safe.contains("--")) safe = safe.replace("--", "- -");
                if (safe.endsWith("-")) safe += " ";
                element.getParentNode().insertBefore(element.getOwnerDocument().createComment(safe), element);
            }
        }
        for (Node n = element.getFirstChild(); n != null; n = n.getNextSibling()) {
            if (n instanceof Element child) emit(child);
        }
    }
}
