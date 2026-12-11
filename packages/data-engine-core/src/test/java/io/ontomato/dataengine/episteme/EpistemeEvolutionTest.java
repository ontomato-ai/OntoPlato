package io.ontomato.dataengine.episteme;

import static org.junit.jupiter.api.Assertions.*;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import java.util.Map;
import org.junit.jupiter.api.Test;

class EpistemeEvolutionTest {
    @Test void snapshotTracksStructureButIgnoresPresentationAndOrdering() {
        var id = JSONObject.of("name", "id", "type", "varchar", "enable", true);
        var status = JSONObject.of("name", "status", "type", "varchar", "enable", true);
        var a = JSONObject.of("classDef", JSONArray.of(JSONObject.of("className", "asset", "label", "Asset", "attrs", JSONArray.of(id, status))), "relationship_rule", Map.of());
        var b = JSONObject.of("classDef", JSONArray.of(JSONObject.of("className", "asset", "label", "Equipment", "attrs", JSONArray.of(status, id))), "relationship_rule", Map.of());
        assertEquals(EpistemeEvolution.snapshot(a), EpistemeEvolution.snapshot(b));
        var original = EpistemeEvolution.snapshot(a);
        status.put("type", "int");
        assertNotEquals(original, EpistemeEvolution.snapshot(a));
    }
}
