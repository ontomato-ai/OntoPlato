package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSON;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.http.converter.json.Jackson2ObjectMapperBuilder;

/**
 * The Workbench parses every serialized entry with a strict schema and rejects unknown keys, so an accessor that a JSON
 * library treats as a property (an {@code is}/{@code get} method) takes every entry down. Keep these key sets identical
 * to {@code applicationPanelUseSchema}, {@code builtinNativeEntrySchema} and {@code frameConversationEntrySchema} in
 * {@code packages/contracts/src/product-catalogue-values.ts}.
 */
class ApplicationPanelUseJsonContractTest {
    private static final Set<String> PANEL_ENTRY_KEYS = Set.of("id", "pageKey", "panelId", "path", "defaultAgent",
            "names", "inMenu", "descriptions", "icon", "inputs", "groupKey", "pageComposer", "detailOf");
    private static final Set<String> NATIVE_ENTRY_KEYS = Set.of("id", "pageKey", "kind", "path", "names", "inMenu",
            "descriptions", "icon", "groupKey");
    private static final Set<String> FRAME_CONVERSATION_ENTRY_KEYS = union(NATIVE_ENTRY_KEYS, Set.of("defaultAgent"));

    private static final ObjectMapper JACKSON = Jackson2ObjectMapperBuilder.json().build();

    @Test void everySerializedEntryUsesOnlyTheKeysTheWorkbenchSchemaAccepts() throws Exception {
        var names = Map.of("en", "Members");
        var list = new ApplicationPanelUse("members", "members", "governance-members", "/permissions/members",
                null, names, Map.of("en", "Who is in this domain"), Map.of("panel", Map.of("value", "x")), "people",
                "users", null, "none", true, null);
        var detail = new ApplicationPanelUse("member-detail", "member-detail", "governance-member-detail",
                "/permissions/members/detail", null, names, null, null, null, null, null, null, false, "members");
        var nativePage = new ApplicationPanelUse("settings", "settings", null, "/settings", null, names, null, null,
                "system", null, ApplicationPanelUse.NATIVE_KIND, null, null, null);
        var conversation = new ApplicationPanelUse("chat", "chat", null, "/chat",
                new DefaultAgentTarget("preset", null, "data-agent"), names, null, null, null, null,
                ApplicationPanelUse.FRAME_CONVERSATION_KIND, null, null, null);

        for (var entry : List.of(list, detail)) assertKeys(entry, PANEL_ENTRY_KEYS);
        assertKeys(nativePage, NATIVE_ENTRY_KEYS);
        assertKeys(conversation, FRAME_CONVERSATION_ENTRY_KEYS);
        assertEquals("members", JACKSON.readTree(JACKSON.writeValueAsString(detail)).get("detailOf").asText());
    }

    private static void assertKeys(ApplicationPanelUse entry, Set<String> allowed) throws Exception {
        var jackson = new HashSet<String>();
        JACKSON.readTree(JACKSON.writeValueAsString(entry)).fieldNames().forEachRemaining(jackson::add);
        var fastjson = JSON.parseObject(JSON.toJSONString(entry)).keySet();
        assertTrue(allowed.containsAll(jackson), entry.id() + " Jackson keys " + jackson + " not within " + allowed);
        assertTrue(allowed.containsAll(fastjson), entry.id() + " fastjson keys " + fastjson + " not within " + allowed);
    }

    private static Set<String> union(Set<String> a, Set<String> b) {
        var all = new HashSet<>(a);
        all.addAll(b);
        return Set.copyOf(all);
    }
}
