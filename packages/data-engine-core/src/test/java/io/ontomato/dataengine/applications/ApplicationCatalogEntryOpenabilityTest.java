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
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.productstorage.PanelLookup;
import io.ontomato.dataengine.productstorage.PanelLookup.PanelFacts;
import io.ontomato.dataengine.service.BuiltinProductIds;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ObjectVisibilityRange;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationWildcards;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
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
        assertEquals(Set.of("objectKind", "objectKindLabel", "verb", "verbLabel"), refused.params().keySet());
        assertEquals("PANEL", refused.params().get("objectKind"));
        assertEquals("USE", refused.params().get("verb"));
    }

    @Test
    void applicationEditRetainsSafePermissionParamsAndTheApplicationCode() {
        var app = domainApp("app-one", "frame", List.of(), List.of());
        var auth = EntryAuthorizationFixture.allowEntries();
        var params = Map.<String, Object>of("objectKind", "APPLICATION", "objectKindLabel", "Application",
            "verb", "EDIT", "verbLabel", "Edit");
        var refusal = new AuthorizationService.Decision(false, "OBJECT_FORBIDDEN", "Edit denied", params);
        var installation = UUID.randomUUID();
        when(auth.decide(any(), any(AuthorizationService.ObjectAccess.class))).thenReturn(refusal);
        when(auth.decideEdit(any(), eq(ApplicationCatalog.applicationTarget(app)), any(), eq(installation))).thenReturn(refusal);
        var catalog = catalogWithAuthorization(List.of(app), Map.of(),
            new ObjectVisibilityRange(READER, Set.of(), false), auth);
        var user = new QueryAccessService.GrantUser(READER, DOMAIN);
        var ordinary = assertThrows(PlatformRefusalException.class, () -> catalog.requireDomainMaintainer(app, user));
        var installed = assertThrows(PlatformRefusalException.class, () -> catalog.requireDomainMaintainer(app, user, installation));
        assertEquals("APPLICATION_FORBIDDEN", ordinary.code());
        assertEquals(params, ordinary.params());
        assertEquals(ordinary.code(), installed.code());
        assertEquals(params, installed.params());

        app.put("domainId", "other-domain");
        assertTrue(assertThrows(PlatformRefusalException.class, () -> catalog.requireDomainMaintainer(app, user)).params().isEmpty());
        app.remove("domainId");
        assertTrue(assertThrows(PlatformRefusalException.class, () -> catalog.requireDomainMaintainer(app, user, installation)).params().isEmpty());
    }

    @Test
    void entryWildcardsAdmitNewPagesInTheirScopeOnlyWhenPanelsCanBeUsed() {
        var one = domainApp("app-one", "frame-ok",
                List.of(panelUse("new", "panel-ok", "/applications/app-one/new", null),
                        panelUse("blocked", "panel-private", "/applications/app-one/blocked", null)), List.of());
        var two = domainApp("app-two", "frame-ok",
                List.of(panelUse("new", "panel-ok", "/applications/app-two/new", null)), List.of());
        var panelFacts = Map.of("frame-ok", new PanelFacts("frame-ok", DOMAIN, "author"),
                "panel-ok", new PanelFacts("panel-ok", DOMAIN, "author"),
                "panel-private", new PanelFacts("panel-private", DOMAIN, "author"));
        var store = mock(JdbcAuthorizationStore.class);
        var auth = spy(new AuthorizationService(mock(AuthorizationSubjects.class), store, new ManagementOperations(List.of()),
                mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class)));
        var catalog = catalogWithAuthorization(List.of(one, two), panelFacts,
                new ObjectVisibilityRange(READER, Set.of("frame-ok", "panel-ok"), false), auth);
        var subject = new SubjectContext(new VerifiedIdentity(DOMAIN, READER, AuthorizationService.CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false), Map.of(), Set.of("p"), Set.of());
        when(store.storedOwnerFacts(any())).thenAnswer(call -> {
            ObjectTarget target = call.getArgument(0);
            return catalog.entryOwnerFacts(DOMAIN, target.id());
        });
        when(store.registeredTarget(any())).thenAnswer(call -> {
            ObjectTarget target = call.getArgument(0);
            return catalog.registeredEntryIds(DOMAIN, Set.of(target.id())).contains(target.id());
        });
        var key = new java.util.concurrent.atomic.AtomicReference<>("app-one/*");
        when(store.objectGrants(any(), eq(Verb.ENTER), eq(Set.of("p")))).thenAnswer(call -> {
            ObjectTarget target = call.getArgument(0);
            var grant = new ObjectGrant("p", new ObjectTarget(DOMAIN, Kind.ENTRY, key.get()), Verb.ENTER, null);
            return AuthorizationWildcards.matches(target, grant) ? List.of(grant) : List.of();
        });

        assertEquals(Set.of("app-one/new"), catalog.openableEntryIds(subject));
        verify(catalog).all();
        assertEquals("OBJECT_FORBIDDEN", catalog.admitOpenableEntry("app-one", "blocked", subject).code());
        assertFalse(catalog.admitOpenableEntry("app-two", "new", subject).allowed());

        key.set("*");
        assertEquals(Set.of("app-one/new", "app-two/new"), catalog.openableEntryIds(subject));
        assertEquals("OBJECT_FORBIDDEN", catalog.admitOpenableEntry("app-one", "blocked", subject).code());
        assertTrue(catalog.admitOpenableEntry("app-two", "new", subject).allowed());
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

    @Test
    void authorsAndCoauthorsEnterAllEntriesOfTheirPrivateAppWhileOtherMembersAreDenied() {
        var main = panelUse("main", "panel-shared", "/applications/app-private/main", "main");
        var detail = new ApplicationPanelUse("detail", "detail", "panel-author-only", "/applications/app-private/detail",
                null, Map.of("en", "Detail"), null, null, null, null, null, null, false);
        var group = new ApplicationCatalog.Group("main", Map.of("en", "Main"), 1);
        var app = domainApp("app-private", ApplicationCatalog.DEFAULT_FRAME_PANEL_ID, List.of(main, detail), List.of(group));
        app.put("ownerUserId", "author-a");
        app.put("coauthorIds", List.of("coauthor-b"));

        var panels = Map.of(
                ApplicationCatalog.DEFAULT_FRAME_PANEL_ID, new PanelFacts(ApplicationCatalog.DEFAULT_FRAME_PANEL_ID, null, null),
                "panel-shared", new PanelFacts("panel-shared", DOMAIN, "author-a"),
                "panel-author-only", new PanelFacts("panel-author-only", DOMAIN, "author-a"));

        var subjects = mock(AuthorizationSubjects.class);
        var store = mock(JdbcAuthorizationStore.class);
        var memberPolicy = "domain-member-policy";
        for (String userId : List.of("author-a", "coauthor-b", "member-c")) {
            when(subjects.resolveRoles(DOMAIN, userId)).thenReturn(
                    new RoleResolution(Set.of("domain_member"), Set.of("domain_member"), List.of(), Set.of(), Map.of(), false));
        }
        when(store.policies(DOMAIN, Set.of("domain_member"))).thenReturn(List.of(
                new io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef(
                        "domain_member", memberPolicy,
                        io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind.OBJECT)));
        // No ENTRY grants exist at all (application published with initialOpenEntryIds = []).
        when(store.objectGrants(any(), eq(Verb.ENTER), any())).thenReturn(List.of());
        // Domain members can use the default frame and the shared panel, but NOT panel-author-only.
        when(store.objectKeysByVerb(DOMAIN, Kind.PANEL, Set.of(Verb.USE, Verb.EDIT), Set.of(memberPolicy)))
                .thenReturn(Map.of(Verb.USE, Set.of(ApplicationCatalog.DEFAULT_FRAME_PANEL_ID, "panel-shared")));

        when(store.publishedObjectFacts(DOMAIN, Kind.PANEL)).thenReturn(panels.entrySet().stream()
                .collect(java.util.stream.Collectors.toMap(Map.Entry::getKey,
                        item -> new io.ontomato.dataengine.service.authorization.AuthorizationTypes.OwnerFacts(
                                item.getValue().ownerId(),
                                io.ontomato.dataengine.service.authorization.AuthorizationTypes.DefinitionState.PUBLISHED,
                                item.getValue().effectiveCoauthorIds()))));

        var realAuthorization = new AuthorizationService(subjects, store, new ManagementOperations(List.of()),
                mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
        PanelLookup lookup = (domainId, ids) -> {
            var found = new HashMap<String, PanelFacts>();
            for (var id : ids) {
                var panel = panels.get(id);
                if (panel != null && (panel.builtin() || domainId.equals(panel.domainId()))) {
                    found.put(id, panel);
                }
            }
            return found;
        };
        var catalog = spy(new ApplicationCatalog(
                mock(JdbcTemplate.class), mock(TransactionTemplate.class), mock(ApplicationAccess.class),
                "{}", mock(ApplicationIconCatalog.class), mock(SaTokenIdentityService.class),
                mock(MemberPrincipalDirectory.class), realAuthorization, lookup));
        doReturn(List.of(app)).when(catalog).all();

        // 1. Author enters all entries (menu + non-menu detail) and uses both panels with zero policy grants.
        var authorUser = new QueryAccessService.GrantUser("author-a", DOMAIN);
        var authorSubject = realAuthorization.resolveSubject(
                new VerifiedIdentity(DOMAIN, "author-a", AuthorizationService.CredentialLimit.UNRESTRICTED));
        var authorNav = catalog.visible(authorUser);
        assertEquals(1, authorNav.size());
        assertEquals(List.of(main.path(), detail.path()), authorNav.getFirst().getList("entryPaths", String.class));
        assertTrue(catalog.canEnter("app-private", authorUser));
        assertTrue(catalog.admitOpenableEntry("app-private", "main", authorSubject).allowed());
        assertTrue(catalog.admitOpenableEntry("app-private", "detail", authorSubject).allowed());
        assertEquals(main, catalog.openPanelEntry(main.path(), null, null, authorSubject).getObject("use", ApplicationPanelUse.class));
        assertEquals(detail, catalog.openPanelEntry(detail.path(), null, null, authorSubject).getObject("use", ApplicationPanelUse.class));
        assertTrue(catalog.panelPlacementAdmissions(authorSubject).apply("app-private", "detail").decision().allowed());

        // 2. Ordinary member cannot see or enter any entry.
        var memberUser = new QueryAccessService.GrantUser("member-c", DOMAIN);
        var memberSubject = realAuthorization.resolveSubject(
                new VerifiedIdentity(DOMAIN, "member-c", AuthorizationService.CredentialLimit.UNRESTRICTED));
        assertTrue(catalog.visible(memberUser).isEmpty());
        assertFalse(catalog.canEnter("app-private", memberUser));
        var memberDenied = catalog.admitOpenableEntry("app-private", "main", memberSubject);
        assertFalse(memberDenied.allowed());
        assertEquals("ENTRY_FORBIDDEN", memberDenied.code());
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(ResponseStatusException.class,
                () -> catalog.openPanelEntry(main.path(), null, null, memberSubject)).getStatusCode());

        // 3. Coauthor enters entries without any entry policy grant, while panel USE stays independently enforced.
        var coauthorUser = new QueryAccessService.GrantUser("coauthor-b", DOMAIN);
        var coauthorSubject = realAuthorization.resolveSubject(
                new VerifiedIdentity(DOMAIN, "coauthor-b", AuthorizationService.CredentialLimit.UNRESTRICTED));
        var coauthorNav = catalog.visible(coauthorUser);
        assertEquals(1, coauthorNav.size());
        assertEquals(List.of(main.path()), coauthorNav.getFirst().getList("entryPaths", String.class));
        assertTrue(catalog.admitOpenableEntry("app-private", "main", coauthorSubject).allowed());
        var coauthorPrivatePanel = catalog.admitOpenableEntry("app-private", "detail", coauthorSubject);
        assertFalse(coauthorPrivatePanel.allowed());
        assertEquals("OBJECT_FORBIDDEN", coauthorPrivatePanel.code());

        // 4. Removing the coauthor denies entry access immediately without changing policies.
        app.put("coauthorIds", List.of());
        assertTrue(catalog.visible(coauthorUser).isEmpty());
        assertEquals("ENTRY_FORBIDDEN", catalog.admitOpenableEntry("app-private", "main", coauthorSubject).code());

        // 5. entryOwnerFacts returns ownership only for currently registered entries in the same domain.
        assertEquals("author-a", catalog.entryOwnerFacts(DOMAIN, "app-private/main").ownerId());
        assertEquals("author-a", catalog.entryOwnerFacts(DOMAIN, "app-private/detail").ownerId());
        assertEquals(null, catalog.entryOwnerFacts(DOMAIN, "app-private/deleted"));
        assertEquals(null, catalog.entryOwnerFacts("other-domain", "app-private/main"));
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
        doReturn(Map.of(Verb.USE, panelUseRange))
                .when(authorization).readObjectRanges(any(), eq(Kind.PANEL), any());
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
