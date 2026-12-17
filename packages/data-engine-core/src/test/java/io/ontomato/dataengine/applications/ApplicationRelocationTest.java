package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;

class ApplicationRelocationTest {

    @Test
    void relocatesTwoCopiesWithIndependentPageKeysPathsAndOwnedProductIds() {
        var uses = List.of(
                new ApplicationPanelUse("main", "main", "panel-src", "/inspection/main", null, Map.of("en", "Main")),
                new ApplicationPanelUse("detail", "inspection-detail", "panel-detail", "/inspection/items/detail", null, Map.of("en", "Detail")));
        var delivery = new ApplicationCatalog.Delivery(
                List.of("panel-src", "panel-detail", "shared-panel"),
                List.of("proj-src", "shared-proj"),
                List.of("@ontomato/sdk:ObjectList"),
                List.of(),
                List.of());

        var first = ApplicationRelocation.relocate(
                "app-first", "/inspection", uses, "panel-src", delivery,
                List.of("panel-src", "panel-detail"), List.of("proj-src"));
        var second = ApplicationRelocation.relocate(
                "app-second", "/inspection", uses, "panel-src", delivery,
                List.of("panel-src", "panel-detail"), List.of("proj-src"));

        assertEquals("/applications/app-first", first.entry().path());
        assertEquals("panels", first.entry().renderer());
        assertEquals(List.of(), first.initialOpenEntryIds());
        assertEquals("app-first:main", first.panelUses().get(0).pageKey());
        assertEquals("app-first:detail", first.panelUses().get(1).pageKey());
        assertEquals("app-second:main", second.panelUses().get(0).pageKey());
        assertEquals("app-second:detail", second.panelUses().get(1).pageKey());
        assertNotEquals(first.panelUses().get(0).pageKey(), second.panelUses().get(0).pageKey());

        assertEquals("/applications/app-first/main", first.panelUses().get(0).path());
        assertEquals("/applications/app-first/items/detail", first.panelUses().get(1).path());
        assertEquals("app-first-panel-1", first.panelUses().get(0).panelId());
        assertEquals("app-first-panel-2", first.panelUses().get(1).panelId());
        assertEquals("app-first-panel-1", first.framePanelId());
        assertEquals(List.of("app-first-panel-1", "app-first-panel-2", "shared-panel"), first.delivery().panels());
        assertEquals(List.of("app-first-projection-1", "shared-proj"), first.delivery().projections());
        assertEquals("/applications/app-first", first.pathMap().get("/inspection"));
        assertEquals("/applications/app-first/main", first.pathMap().get("/inspection/main"));
        assertEquals("app-first:main", first.pageKeyMap().get("main"));
    }

    @Test
    void copyRelocationKeepsExternalPanelIdsWhileReassigningPageKeysAndDeduplicatingPaths() {
        var uses = List.of(
                new ApplicationPanelUse("overview", "shared-page", "panel-existing", "/applications/app-src", null, Map.of("en", "Overview")),
                new ApplicationPanelUse("fallback", "other-page", "panel-existing", "/applications/app-src", null, Map.of("en", "Fallback")));

        var plan = ApplicationRelocation.relocate(
                "app-copy", "/applications/app-src", uses, "builtin-product-platform-frame", null, List.of(), List.of());

        assertEquals("panel-existing", plan.panelUses().get(0).panelId());
        assertEquals("builtin-product-platform-frame", plan.framePanelId());
        assertEquals("app-copy:overview", plan.panelUses().get(0).pageKey());
        assertEquals("app-copy:fallback", plan.panelUses().get(1).pageKey());
        assertEquals("/applications/app-copy", plan.panelUses().get(0).path());
        assertEquals("/applications/app-copy/fallback", plan.panelUses().get(1).path());
        assertTrue(plan.panelIdMap().isEmpty());
        assertTrue(plan.projectionIdMap().isEmpty());
    }

    @Test
    void disambiguatesCollidingEntryPathsAndOmitsNullDeliverySkillFieldsInJacksonJson() throws Exception {
        var uses = List.of(
                new ApplicationPanelUse("home", "p1", "panel-a", "/inspection/detail", null, Map.of("en", "Home")),
                new ApplicationPanelUse("detail", "p2", "panel-b", "/detail", null, Map.of("en", "Detail")));
        var delivery = new ApplicationCatalog.Delivery(
                List.of("panel-a"),
                List.of(),
                List.of(),
                List.of(),
                List.of(new ApplicationCatalog.SkillRef(
                        new ApplicationCatalog.SkillNamespace("provider", "platform", null), "ontoplato-chart")));

        var plan = ApplicationRelocation.relocate(
                "app-multi", "/inspection", uses, null, delivery, List.of("panel-a", "panel-b"), List.of());

        assertEquals("/applications/app-multi/detail", plan.panelUses().get(0).path());
        assertEquals("/applications/app-multi/detail-2", plan.panelUses().get(1).path());

        var json = new ObjectMapper().writeValueAsString(plan);
        assertFalse(json.contains("\"domainId\":null"), "SkillNamespace must omit null domainId for strict contracts");
        assertTrue(json.contains("\"provider\":\"platform\""));
    }

    @Test
    void stripsSourceApplicationNamespacePrefixForSiblingEntryPaths() {
        var uses = List.of(
                new ApplicationPanelUse("catalog", "old-catalog", "p1", "/applications/app-old/catalog", null, Map.of("en", "Catalog")),
                new ApplicationPanelUse("detail", "old-detail", "p2", "/applications/app-old/detail", null, Map.of("en", "Detail")));

        var plan = ApplicationRelocation.relocate(
                "app-new", "/applications/app-old/catalog", uses, null, null, List.of("p1", "p2"), List.of());

        assertEquals("/applications/app-new", plan.panelUses().get(0).path());
        assertEquals("/applications/app-new/detail", plan.panelUses().get(1).path());
    }
    @Test
    void upgradeRetainsLocalIdentityAndReservesOldPathsForRetainedEntries() {
        var kept = new ApplicationPanelUse("old", "app-x:old", "app-x-panel-1", "/applications/app-x/main",
                null, Map.of("en", "Original"));
        var incoming = List.of(
                new ApplicationPanelUse("new", "source:new", "p-new", "/source/main", null, Map.of("en", "New")),
                new ApplicationPanelUse("old", "source:old", "p-old", "/source/renamed", null, Map.of("en", "Renamed")));
        var previous = new ApplicationRelocation.Existing(List.of(kept),
                Map.of("p-old", "app-x-panel-1"), Map.of("view-old", "app-x-projection-1"));
        var upgrade = ApplicationRelocation.relocate("app-x", "/source", incoming, null, null,
                List.of("p-new", "p-old"), List.of("view-new", "view-old"), previous);

        var retained = upgrade.panelUses().get(1);
        assertEquals(kept.id(), retained.id());
        assertEquals(kept.pageKey(), retained.pageKey());
        assertEquals(kept.path(), retained.path());
        assertEquals(kept.panelId(), retained.panelId());
        assertEquals("app-x-projection-1", upgrade.projectionIdMap().get("view-old"));
        assertNotEquals(kept.path(), upgrade.panelUses().getFirst().path());
        assertNotEquals(kept.panelId(), upgrade.panelIdMap().get("p-new"));
    }
}
