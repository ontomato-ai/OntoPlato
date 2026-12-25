package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import org.junit.jupiter.api.Test;

class OpportunityArchivePreparationTest {
    private static JSONObject prepared(String date, Object newValue) {
        return JSONObject.of("object_id", "opp", "changes", JSONArray.of(JSONObject.of(
            "attribute_name", "pain_points", "old_value", "prior", "new_value", newValue,
            "changed_at", date, "section_title", date + " update", "source", "page")));
    }

    @Test void retriesIgnoreAttemptTimestampsButRetainNullAndBusinessValues() {
        var initial = prepared("2026-12-25 12:00:00", null);
        assertTrue(EpistemeActions.sameArchivePreparation(initial, prepared("2026-12-25 12:01:00", null)));
        assertFalse(EpistemeActions.sameArchivePreparation(initial, prepared("2026-12-25 12:01:00", "replacement")));
        var elsewhere = prepared("2026-12-25 12:01:00", null);
        elsewhere.put("object_id", "another");
        assertFalse(EpistemeActions.sameArchivePreparation(initial, elsewhere));
    }

    @Test void confirmedValuesRemainLiteralTextAndClearValuesAreExplicit() {
        var first = JSONObject.of("attribute_name", "pain_points", "old_value", "<b>Old note</b>", "new_value", null,
            "changed_at", "2026-12-25 12:00:00", "section_title", "Change one", "source", "页面编辑");
        var second = JSONObject.of("attribute_name", "summary", "old_value", null, "new_value", "Proposal " + (char) 96 + " [source](https://example.invalid)",
            "changed_at", "2026-12-25 12:00:00", "section_title", "Change two", "source", "页面编辑");
        String result = EpistemeActions.appendOpportunityChanges("# Archive\n", JSONArray.of(first, second),
            "fixture-event", "actor-1", "销售同事");
        assertTrue(result.contains("操作人：销售同事（actor-1）"));
        assertTrue(result.contains("新值：（未填写）"));
        org.junit.jupiter.api.Assertions.assertEquals(1, result.split("archive-event:", -1).length - 1);
        var parsed = org.commonmark.parser.Parser.builder().build().parse(result);
        var blocks = new java.util.ArrayList<String>();
        parsed.accept(new org.commonmark.node.AbstractVisitor() {
            @Override public void visit(org.commonmark.node.Code node) { blocks.add(node.getLiteral()); }
            @Override public void visit(org.commonmark.node.Link node) { throw new AssertionError("A field value was interpreted as an active link"); }
            @Override public void visit(org.commonmark.node.HtmlInline node) { throw new AssertionError("A field value was interpreted as HTML"); }
        });
        org.junit.jupiter.api.Assertions.assertEquals(java.util.List.of("\"<b>Old note</b>\"",
            "\"Proposal " + (char) 96 + " [source](https://example.invalid)\""), blocks);
    }

    @Test void existingArchiveHeadingChangesToTheStableFileTitle() {
        org.junit.jupiter.api.Assertions.assertEquals("# 商机档案 - EX-1 - opp-1.md\n\nDetails",
            EpistemeActions.canonicalizeArchiveHeading("# Old project name\n\nDetails", "商机档案 - EX-1 - opp-1.md"));
        org.junit.jupiter.api.Assertions.assertEquals("# 商机档案 - EX-1 - opp-1.md\n\nBody",
            EpistemeActions.canonicalizeArchiveHeading("Body", "商机档案 - EX-1 - opp-1.md"));
    }

    @Test void existingFrontMatterAndBodySurviveHeadingNormalization() {
        String frontMatter = "---\r\narchive_schema: fixture/v1\r\nobject_id: opp-1\r\n---\r\n";
        String normalized = EpistemeActions.canonicalizeArchiveHeading(frontMatter + "\r\n# Legacy\r\n\r\nNotes\r\n", "Canonical.md");
        org.junit.jupiter.api.Assertions.assertEquals(frontMatter + "\r\n# Canonical.md\r\n\r\nNotes\r\n", normalized);
        org.junit.jupiter.api.Assertions.assertEquals(normalized, EpistemeActions.canonicalizeArchiveHeading(normalized, "Canonical.md"));
    }

    @Test void standardArchiveTitleIsStableAndIncludesBusinessAndObjectIdentity() {
        org.junit.jupiter.api.Assertions.assertEquals("商机档案 - EX-1 - opp-1.md", EpistemeActions.opportunityArchiveTitle("EX-1", "opp-1"));
        org.junit.jupiter.api.Assertions.assertNotEquals(EpistemeActions.opportunityArchiveTitle("EX-1", "opp-1"),
            EpistemeActions.opportunityArchiveTitle("EX-1", "opp-2"));
        org.junit.jupiter.api.Assertions.assertThrows(IllegalArgumentException.class,
            () -> EpistemeActions.opportunityArchiveTitle("EX/1", "opp-1"));
    }

}
