package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.spy;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.productstorage.PanelLookup;
import io.ontomato.dataengine.productstorage.PanelLookup.PanelFacts;
import io.ontomato.dataengine.service.BuiltinProductIds;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ObjectVisibilityRange;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

class ApplicationCatalogEntryOpenabilityTest {
    private static final String DOMAIN = "domain-a";
    private static final String READER = "reader";

    @Test
    void diagnosisEntryOpensWithItsDependencyRootsAndRequiresTheDefaultFrame() throws Exception {
        ApplicationCatalog.Builtin operations;
        try (var source = getClass().getResourceAsStream("/applications/operations.json")) {
            operations = JSON.parseObject(source, ApplicationCatalog.Builtin.class);
        }
        var uses = operations.declaration().panelUses();
        var app = JSONObject.of("id", operations.id(), "kind", operations.kind(), "entry", operations.entry(),
                "names", operations.declaration().names(), "groups", operations.declaration().groups(),
                "panelUses", uses, "panelSettings", new JSONObject());
        var frame = ApplicationCatalog.DEFAULT_FRAME_PANEL_ID;
        var conversation = BuiltinProductIds.PLATFORM_CONVERSATION_PANEL_ID;
        var available = Map.of(frame, new PanelFacts(frame, null, null),
                conversation, new PanelFacts(conversation, null, null));
        var entryId = "operations/ops-diagnosis";
        var roots = ApplicationEntryEvents.roots(app, uses).get(entryId);
        assertEquals(List.of(frame, conversation), roots.panelIds());

        var catalog = catalogWithEntries(List.of(app), available,
                new ObjectVisibilityRange(READER, Set.copyOf(roots.panelIds()), false), Set.of(entryId));
        var open = catalog.admitOpenableEntry("operations", "ops-diagnosis", subjectOf(READER));
        assertTrue(open.allowed());

        var withoutFrame = catalogWithEntries(List.of(app), available,
                new ObjectVisibilityRange(READER, Set.of(conversation), false), Set.of(entryId));
        var refused = withoutFrame.admitOpenableEntry("operations", "ops-diagnosis", subjectOf(READER));
        assertFalse(refused.allowed());
        assertEquals("OBJECT_FORBIDDEN", refused.code());
    }

    @Test
    void framePanelForbiddenExcludesAppFromNavigationViewMenuAndOpen() {
        var list = panelUse("list", "panel-list", "/applications/app-demo/list", "main");
        var app = domainApp("app-demo", "frame-custom", List.of(list),
            List.of(new ApplicationCatalog.Group("main", Map.of("en", "Main"), 1)));
        var catalog = catalogWith(
            List.of(app),
            Map.of(
                "frame-custom", new PanelFacts("frame-custom", DOMAIN, "author"),
                "panel-list", new PanelFacts("panel-list", DOMAIN, "author")
            ),
            new ObjectVisibilityRange(READER, Set.of("panel-list"), false)
        );
        var user = new QueryAccessService.GrantUser(READER, DOMAIN);
        var subject = subjectOf(READER);

        assertTrue(catalog.visible(user).isEmpty());
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class, () -> catalog.view("app-demo", user)).getStatusCode());
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class, () -> catalog.panelUses("app-demo", user)).getStatusCode());
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class, () -> catalog.resolveEntry(list.path(), user)).getStatusCode());
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class, () -> catalog.openPanelEntry(list.path(), null, null, subject)).getStatusCode());
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class, () -> catalog.openPanelEntry("/applications/app-demo", null, null, subject)).getStatusCode());

        var admitted = catalog.admitOpenableEntry("app-demo", "list", subject);
        assertFalse(admitted.allowed());
        assertFalse(admitted.unavailable());
        assertEquals("OBJECT_FORBIDDEN", admitted.code());
    }

    @Test
    void framePanelMissingExcludesAppAndReturnsNotFoundOnOpen() {
        var list = panelUse("list", "panel-list", "/applications/app-demo/list", null);
        var app = domainApp("app-demo", "frame-deleted", List.of(list), List.of());
        var catalog = catalogWith(
            List.of(app),
            Map.of("panel-list", new PanelFacts("panel-list", DOMAIN, "author")),
            new ObjectVisibilityRange(READER, Set.of("frame-deleted", "panel-list"), false)
        );
        var user = new QueryAccessService.GrantUser(READER, DOMAIN);
        var subject = subjectOf(READER);

        assertTrue(catalog.visible(user).isEmpty());
        assertEquals(HttpStatus.NOT_FOUND, assertThrows(ResponseStatusException.class, () -> catalog.openPanelEntry(list.path(), null, null, subject)).getStatusCode());
        var admitted = catalog.admitOpenableEntry("app-demo", "list", subject);
        assertFalse(admitted.allowed());
        assertTrue(admitted.unavailable());
        assertEquals("PRODUCT_UNAVAILABLE", admitted.code());
    }

    @Test
    void navigationViewInAppMenuAndOpenAgreeWhenOnlySubsetOfContentPanelsAreUsable() {
        var openEntry = panelUse("open", "panel-open", "/applications/app-demo/open", "open-group");
        var forbiddenEntry = panelUse("secret", "panel-secret", "/applications/app-demo/secret", "secret-group");
        var missingEntry = panelUse("gone", "panel-missing", "/applications/app-demo/gone", "secret-group");
        var openGroup = new ApplicationCatalog.Group("open-group", Map.of("en", "Open"), 1);
        var secretGroup = new ApplicationCatalog.Group("secret-group", Map.of("en", "Secret"), 2);
        var app = domainApp("app-demo", "frame-ok", List.of(forbiddenEntry, openEntry, missingEntry), List.of(openGroup, secretGroup));
        app.getJSONObject("entry").put("home", forbiddenEntry.path());

        var catalog = catalogWith(
            List.of(app),
            Map.of(
                "frame-ok", new PanelFacts("frame-ok", DOMAIN, "author"),
                "panel-open", new PanelFacts("panel-open", DOMAIN, READER),
                "panel-secret", new PanelFacts("panel-secret", DOMAIN, "author")
            ),
            new ObjectVisibilityRange(READER, Set.of("frame-ok"), false)
        );
        var user = new QueryAccessService.GrantUser(READER, DOMAIN);
        var subject = subjectOf(READER);

        var nav = catalog.visible(user);
        assertEquals(1, nav.size());
        assertEquals(List.of(openEntry.path()), nav.getFirst().getList("entryPaths", String.class));
        assertEquals(openEntry.path(), nav.getFirst().getJSONObject("entry").getString("home"));

        var detail = catalog.view("app-demo", user);
        assertEquals(List.of(openEntry), detail.getList("panelUses", ApplicationPanelUse.class));

        var opened = catalog.openPanelEntry("/applications/app-demo", null, null, subject);
        assertEquals(openEntry, opened.getObject("use", ApplicationPanelUse.class));
        var menu = (ApplicationCatalog.EntryMenu) opened.get("menu");
        assertEquals(List.of(openEntry), menu.panelUses());
        assertEquals(List.of(openGroup), menu.groups());

        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class,
            () -> catalog.openPanelEntry(forbiddenEntry.path(), null, null, subject)).getStatusCode());
        assertEquals(HttpStatus.NOT_FOUND, assertThrows(ResponseStatusException.class,
            () -> catalog.openPanelEntry(missingEntry.path(), null, null, subject)).getStatusCode());

        assertTrue(catalog.admitOpenableEntry("app-demo", "open", subject).allowed());
        assertEquals("OBJECT_FORBIDDEN", catalog.admitOpenableEntry("app-demo", "secret", subject).code());
        assertEquals("PRODUCT_UNAVAILABLE", catalog.admitOpenableEntry("app-demo", "gone", subject).code());
    }

    @Test
    void linkApplicationsWithoutPanelRegistrationsDependOnlyOnEntryEnter() {
        var linkApp = JSONObject.of(
            "id", "data-governance",
            "kind", "link",
            "entry", JSONObject.of("path", "/__external/dg", "entryKey", "data-governance", "renderer", "data-governance"),
            "names", Map.of("en", "Data Governance"),
            "groups", List.of(),
            "panelUses", List.of());
        var catalog = catalogWith(
            List.of(linkApp),
            Map.of(),
            new ObjectVisibilityRange(null, Set.of(), false)
        );
        var user = new QueryAccessService.GrantUser(READER, DOMAIN);
        var nav = catalog.visible(user);
        assertEquals(1, nav.size());
        assertEquals("data-governance", nav.getFirst().getString("id"));
    }

    @Test
    void detailEntryRequiresItsOwnGrantSeparatelyFromListEntry() {
        var list = panelUse("list", "panel-list", "/applications/app-demo/list", "main");
        var detail = new ApplicationPanelUse("detail", "detail", "panel-detail", "/applications/app-demo/detail",
            null, Map.of("en", "Detail"), null, null, null, null, null, null, false);
        var app = domainApp("app-demo", "frame-ok", List.of(list, detail),
            List.of(new ApplicationCatalog.Group("main", Map.of("en", "Main"), 1)));
        var panels = Map.of(
            "frame-ok", new PanelFacts("frame-ok", DOMAIN, "author"),
            "panel-list", new PanelFacts("panel-list", DOMAIN, "author"),
            "panel-detail", new PanelFacts("panel-detail", DOMAIN, "author"));
        var panelRange = new ObjectVisibilityRange(READER, Set.of("frame-ok", "panel-list", "panel-detail"), false);
        var user = new QueryAccessService.GrantUser(READER, DOMAIN);
        var subject = subjectOf(READER);

        // Granting only the list entry admits the list, while refusing the ungranted detail entry.
        var listOnlyCatalog = catalogWithEntries(List.of(app), panels, panelRange, Set.of("app-demo/list"));
        assertEquals(List.of(list.path()), listOnlyCatalog.visible(user).getFirst().getList("entryPaths", String.class));
        assertEquals(list, listOnlyCatalog.openPanelEntry(list.path(), null, null, subject).getObject("use", ApplicationPanelUse.class));
        assertTrue(listOnlyCatalog.admitOpenableEntry("app-demo", "list", subject).allowed());
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class,
            () -> listOnlyCatalog.openPanelEntry(detail.path(), null, null, subject)).getStatusCode());
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class,
            () -> listOnlyCatalog.resolveEntry(detail.path(), user)).getStatusCode());
        assertFalse(listOnlyCatalog.admitOpenableEntry("app-demo", "detail", subject).allowed());
        var listOnlyPlacements = listOnlyCatalog.panelPlacementAdmissions(subject);
        assertTrue(listOnlyPlacements.apply("app-demo", "list").decision().allowed());
        assertFalse(listOnlyPlacements.apply("app-demo", "detail").decision().allowed());
        assertEquals("PANEL_ENTRY_NOT_FOUND", listOnlyPlacements.apply("app-demo", "missing").decision().code());
        assertEquals(null, listOnlyPlacements.apply("app-demo", "missing").registration());

        // Granting the detail entry opens it directly while keeping it out of the menu.
        var detailGrantedCatalog = catalogWithEntries(List.of(app), panels, panelRange, Set.of("app-demo/list", "app-demo/detail"));
        assertEquals(List.of(list.path(), detail.path()), detailGrantedCatalog.visible(user).getFirst().getList("entryPaths", String.class));
        var openedDetail = detailGrantedCatalog.openPanelEntry(detail.path(), null, null, subject);
        assertEquals(detail, openedDetail.getObject("use", ApplicationPanelUse.class));
        assertEquals(List.of(list), ((ApplicationCatalog.EntryMenu) openedDetail.get("menu")).panelUses());
        assertEquals(detail, detailGrantedCatalog.resolveEntry(detail.path(), user).getObject("use", ApplicationPanelUse.class));
        assertTrue(detailGrantedCatalog.admitOpenableEntry("app-demo", "detail", subject).allowed());
        var grantedPlacements = detailGrantedCatalog.panelPlacementAdmissions(subject);
        assertTrue(grantedPlacements.apply("app-demo", "detail").decision().allowed());
        assertEquals("panel-detail", grantedPlacements.apply("app-demo", "detail").registration().use().panelId());
    }

    @Test
    void admitOpenableEntrySupportsContentPanelOverrideThroughTheSameRule() {
        var home = panelUse("home", "panel-default-home", "/home", null);
        var app = JSONObject.of(
            "id", "home",
            "kind", "product",
            "entry", JSONObject.of("path", "/home", "renderer", "panels"),
            "names", Map.of("en", "Home"),
            "groups", List.of(),
            "panelUses", List.of(home),
            "panelSettings", JSONObject.of("framePanelId", "frame-ok"));
        var catalog = catalogWith(
            List.of(app),
            Map.of(
                "frame-ok", new PanelFacts("frame-ok", DOMAIN, "author"),
                "panel-default-home", new PanelFacts("panel-default-home", DOMAIN, "author"),
                "panel-custom-ok", new PanelFacts("panel-custom-ok", DOMAIN, "author"),
                "panel-custom-forbidden", new PanelFacts("panel-custom-forbidden", DOMAIN, "author")
            ),
            new ObjectVisibilityRange(READER, Set.of("frame-ok", "panel-default-home", "panel-custom-ok"), false)
        );
        var subject = subjectOf(READER);

        assertTrue(catalog.admitOpenableEntry("home", "home", "panel-custom-ok", subject).allowed());
        var forbidden = catalog.admitOpenableEntry("home", "home", "panel-custom-forbidden", subject);
        assertFalse(forbidden.allowed());
        assertFalse(forbidden.unavailable());
        assertEquals("OBJECT_FORBIDDEN", forbidden.code());
        var missing = catalog.admitOpenableEntry("home", "home", "panel-deleted", subject);
        assertFalse(missing.allowed());
        assertTrue(missing.unavailable());
        assertEquals("PRODUCT_UNAVAILABLE", missing.code());
    }

    private static ApplicationCatalog catalogWith(
            List<JSONObject> apps,
            Map<String, PanelFacts> existingPanels,
            ObjectVisibilityRange panelUseRange) {
        return catalogWithAuthorization(apps, existingPanels, panelUseRange, EntryAuthorizationFixture.allowEntries());
    }

    private static ApplicationCatalog catalogWithEntries(
            List<JSONObject> apps,
            Map<String, PanelFacts> existingPanels,
            ObjectVisibilityRange panelUseRange,
            Set<String> allowedEntryIds) {
        return catalogWithAuthorization(apps, existingPanels, panelUseRange,
            EntryAuthorizationFixture.entries((actor, entryId) -> allowedEntryIds.contains(entryId)));
    }

    private static ApplicationCatalog catalogWithAuthorization(
            List<JSONObject> apps,
            Map<String, PanelFacts> existingPanels,
            ObjectVisibilityRange panelUseRange,
            AuthorizationService authorization) {
        when(authorization.readObjectRanges(any(), eq(Kind.PANEL), any()))
            .thenReturn(Map.of(Verb.USE, panelUseRange));
        PanelLookup lookup = (domainId, ids) -> {
            var found = new HashMap<String, PanelFacts>();
            for (var id : ids) {
                var panel = existingPanels.get(id);
                if (panel != null && (panel.builtin() || domainId.equals(panel.domainId()))) {
                    found.put(id, panel);
                }
            }
            return found;
        };
        var catalog = spy(new ApplicationCatalog(
            mock(JdbcTemplate.class), mock(TransactionTemplate.class), mock(ApplicationAccess.class),
            "{}", mock(ApplicationIconCatalog.class), mock(SaTokenIdentityService.class),
            mock(MemberPrincipalDirectory.class), authorization, lookup));
        doReturn(apps).when(catalog).all();
        return catalog;
    }

    private static SubjectContext subjectOf(String userId) {
        return new SubjectContext(
            new VerifiedIdentity(DOMAIN, userId, AuthorizationService.CredentialLimit.UNRESTRICTED),
            null, Map.of(), Set.of(), Set.of());
    }

    private static ApplicationPanelUse panelUse(String id, String panelId, String path, String groupKey) {
        return new ApplicationPanelUse(id, id, panelId, path, null, Map.of("en", id), null, null, groupKey, null, null, null, true);
    }

    private static JSONObject domainApp(String id, String framePanelId, List<ApplicationPanelUse> uses, List<ApplicationCatalog.Group> groups) {
        return JSONObject.of(
            "id", id,
            "domainId", DOMAIN,
            "ownerUserId", "author",
            "kind", "product",
            "entry", JSONObject.of("path", "/applications/" + id, "renderer", "panels"),
            "names", Map.of("en", id),
            "groups", groups,
            "panelUses", uses,
            "panelSettings", JSONObject.of("framePanelId", framePanelId));
    }
}
