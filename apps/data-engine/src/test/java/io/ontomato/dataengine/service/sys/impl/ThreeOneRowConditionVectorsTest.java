package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Set;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * The 3.1 upgrade (shipped with 4.1.0, source on release-v4.1.0: deploy/upgrade/v3.1/scripts/data_permission.py,
 * final_row_condition) wrote 3.1 row conditions in the current syntax, and migrated sites keep them. For each vector,
 * the current reader must apply the written condition exactly as 3.1 applied the source: string values as literal
 * text, and no escape key, which 3.1 never read.
 */
class ThreeOneRowConditionVectorsTest {

    static final Path VECTORS = Path.of("src/test/resources/three-one-row-condition-literals.json");

    @Test
    void theCurrentReaderAppliesEachWrittenConditionAs31AppliedItsSource() throws Exception {
        JSONArray vectors = JSON.parseArray(Files.readString(VECTORS));
        assertFalse(vectors.isEmpty());
        ParameterizedRowPermissionSvc rules = OrganizationWorld.staffed().rowRules;
        for (Object item : vectors) {
            JSONObject vector = (JSONObject) item;
            JSONObject applied = rules.resolve("p", "lead", vector.getString("final"), Set.of(), "A", new DerivedAttributeReads()).toJSONObject();
            JSONObject in31 = JSON.parseObject(vector.getString("source"));
            withoutEscape(in31);
            assertEquals(in31, applied, vector.getString("final"));
        }
    }

    static void withoutEscape(JSONObject node) {
        node.remove("escape");
        for (String branch : new String[] { "and", "or", "not" }) {
            if (node.get(branch) instanceof JSONArray children) {
                children.forEach(child -> withoutEscape((JSONObject) child));
            }
        }
    }
}
