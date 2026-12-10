package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONObject;
import java.util.List;
import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

class EpistemeLineageTest {
    private JSONObject passage(String id, String text) { return JSONObject.of("id", id, "text", text); }
    @Test void insertedParagraphCannotStealTheIdentityOfAnUnrelatedParagraph() {
        var before = List.of(passage("a", "Inspect the pump every seven days."), passage("b", "Contact the owner after inspection."));
        var after = List.of(passage("new", "A completely new paragraph about accounting."),
            passage("b2", "Contact the owner after inspection."), passage("a2", "Inspect the pump every fourteen days."));
        var matches = EpistemeLineage.match(before, after);
        assertEquals(2, matches.size());
        assertTrue(matches.stream().anyMatch(m -> m.before().getString("id").equals("b") && m.after().getString("id").equals("b2") && m.unchanged()));
        assertTrue(matches.stream().anyMatch(m -> m.before().getString("id").equals("a") && m.after().getString("id").equals("a2") && !m.unchanged()));
    }
    @Test void repeatedTextConsumesEachOldPassageAtMostOnce() {
        var matches = EpistemeLineage.match(List.of(passage("a", "Duplicate evidence")),
            List.of(passage("b", "Duplicate evidence"), passage("c", "Duplicate evidence")));
        assertEquals(1, matches.size());
    }
}
