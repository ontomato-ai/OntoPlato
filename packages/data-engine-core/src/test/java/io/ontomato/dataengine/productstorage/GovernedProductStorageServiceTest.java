package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationController;
import io.ontomato.dataengine.applications.ApplicationErrors;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.applications.ApplicationCatalog.PanelFrameUse;
import io.ontomato.dataengine.applications.ApplicationCatalog.PanelUseLocation;
import io.ontomato.dataengine.applications.ApplicationCatalog.PanelUsers;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import java.sql.Connection;
import javax.sql.DataSource;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.jdbc.datasource.DataSourceUtils;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

class GovernedProductStorageServiceTest {
    private static final String DOMAIN = "test-domain";
    private static final String TIME = "2026-12-01T00:00:00Z";
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final Reference MEMBER = new Reference(TargetKind.PROJECTION, "projection", "member.projection");
    private final GovernedProductStore store = mock(GovernedProductStore.class);
    private final PlatformTransactionManager manager = mock(PlatformTransactionManager.class);
    private final SimpleTransactionStatus tx = new SimpleTransactionStatus();
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final AuthorizationPolicies policies = mock(AuthorizationPolicies.class);
    private final ApplicationCatalog apps = mock(ApplicationCatalog.class);
    private final AuditLogDao audit = mock(AuditLogDao.class);
    private final MarketInstallationStore marketInstallations = mock(MarketInstallationStore.class);
    private final BuiltinProductCatalog builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(
            new BuiltinProductCatalog.Item(Kind.PANEL, "builtin-product-example", "Fixed", true,
                    List.of(new Reference(TargetKind.OBJECT_TYPE, "Example", "panel.object-detail-class")), null),
            new BuiltinProductCatalog.Item(Kind.COMPONENT, "@ontomato/sdk:AgentChat", "AgentChat", null,
                    List.of(), null))));
    private final PlatformComponentPackageStore platformPackages = mock(PlatformComponentPackageStore.class);
    private final GovernedProductStorageService storage = new GovernedProductStorageService(store,
            new TransactionTemplate(manager), builtins, platformPackages, authorization, policies, apps, audit, marketInstallations);
    private final SubjectContext subject = new SubjectContext(new VerifiedIdentity(DOMAIN, "editor",
            CredentialLimit.UNRESTRICTED), null, Map.of(), Set.of(), Set.of());

    @Test
    void publicWritesCannotReplaceOrReferencePersonalIds() {
        var key = key(Kind.PANEL, "personal-panel");
        when(store.sharedIdTaken(key)).thenReturn(true);
        var create = new UpsertInput(DOMAIN, Kind.PANEL, key.id(), "editor", "", "ACTIVE", 0,
                JSON.createObjectNode(), List.of(), null, false);
        assertThrows(GovernedProductStorageService.Conflict.class, () -> storage.upsert(create, null));
        var target = new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.METRIC, "personal-metric");
        when(authorization.storedOwnerFacts(target)).thenReturn(new AuthorizationTypes.OwnerFacts(
                "editor", AuthorizationTypes.DefinitionState.PUBLISHED, List.of(), true));
        var edge = new Reference(TargetKind.METRIC, target.id(), "metric");
        var referring = new UpsertInput(DOMAIN, Kind.PROJECTION, "new-projection", "editor", "", "ACTIVE", 0,
                JSON.createObjectNode(), List.of(edge), null, false);
        assertEquals(400, assertThrows(ResponseStatusException.class, () -> storage.upsert(referring, null))
                .getStatusCode().value());
        verify(store, never()).replaceReferences(any(), any());
    }

    GovernedProductStorageServiceTest() {
        when(manager.getTransaction(any())).thenReturn(tx);
        when(authorization.decideEdit(any(), any(), any(), isNull())).thenCallRealMethod();
    }

    @Test
    void deleteReturnsStructuredEditAndPrivateDraftRefusalsWithoutIdentifyingTheProduct() throws Exception {
        var key = key(Kind.PANEL, "hidden-panel-id");
        when(store.find(key, false, false)).thenReturn(row(Kind.PANEL, key.id(), 1));
        var target = new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.PANEL, key.id());
        var authorizationStore = mock(JdbcAuthorizationStore.class);
        when(authorizationStore.storedOwnerFacts(target)).thenReturn(
                new AuthorizationTypes.OwnerFacts("hidden-owner", AuthorizationTypes.DefinitionState.PUBLISHED),
                new AuthorizationTypes.OwnerFacts("hidden-owner", AuthorizationTypes.DefinitionState.DRAFT));
        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles(DOMAIN, "editor")).thenReturn(
                new AuthorizationTypes.RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false));
        var access = new AuthorizationService(subjects, authorizationStore, null, null, null);
        var products = new GovernedProductStorageService(store, new TransactionTemplate(manager), builtins,
                platformPackages, access, policies, apps, audit, marketInstallations);
        var identity = mock(SaTokenIdentityService.class);
        var user = mock(User.class);
        when(user.isEnable()).thenReturn(true);
        when(user.getId()).thenReturn("editor");
        when(user.getDomainId()).thenReturn(DOMAIN);
        when(identity.getCurrentUser()).thenReturn(user);
        when(identity.workbenchSubjectId(user)).thenReturn("editor");
        var http = MockMvcBuilders.standaloneSetup(new GovernedProductStorageController(
                new WorkbenchServiceAuthentication("test-service"), identity, access, products, null))
                .setControllerAdvice(new BaseControllerAdvice()).build();

        for (var code : List.of("OBJECT_FORBIDDEN", "PRIVATE_DRAFT")) {
            var response = http.perform(post("/internal/product-storage/delete")
                    .header(WorkbenchServiceAuthentication.HEADER, "test-service")
                    .header("Accept-Language", "zh-CN")
                    .contentType(MediaType.APPLICATION_JSON)
                    .content("""
                            {"domainId":"test-domain","kind":"PANEL","id":"hidden-panel-id",
                             "expectedRevision":1,"enforceUserAuthorization":true}
                            """))
                    .andExpect(status().isForbidden())
                    .andExpect(jsonPath("$.code").value(code))
                    .andExpect(jsonPath("$.message").isNotEmpty())
                    .andReturn().getResponse();
            var body = JSON.readTree(response.getContentAsByteArray());
            assertEquals(JSON.valueToTree(Map.of("objectKind", "PANEL", "objectKindLabel", "面板",
                    "verb", "EDIT", "verbLabel", "编辑")), body.get("params"));
            assertEquals(Set.of("code", "message", "params"), JSON.convertValue(body, Map.class).keySet());
            assertFalse(body.toString().contains(key.id()));
            assertFalse(body.toString().contains(row(Kind.PANEL, key.id(), 1).name()));
            assertFalse(body.toString().contains("hidden-owner"));
        }
    }

    @Test
    void ordinaryProductWritesAndDeletesCannotBypassMarketAdmission() {
        var key = key(Kind.PANEL, "panel");
        var instanceId = java.util.UUID.randomUUID();
        var installation = mock(MarketInstallationStore.Installation.class);
        when(installation.instanceId()).thenReturn(instanceId);
        when(marketInstallations.findByProduct(DOMAIN, "PANEL", "panel")).thenReturn(List.of(installation));
        when(marketInstallations.blocksProductWrite(eq(DOMAIN), eq("PANEL"), eq("panel"), nullable(java.util.UUID.class)))
                .thenCallRealMethod();
        doCallRealMethod().when(marketInstallations).requireProductWrite(eq(DOMAIN), eq("PANEL"), eq("panel"),
                nullable(java.util.UUID.class));
        var input = write(Kind.PANEL, "panel", 7, null, false);

        assertTrue(storage.authorizationReadOnly(DOMAIN, Kind.PANEL, "panel", null));
        for (var write : List.<org.junit.jupiter.api.function.Executable>of(
                () -> storage.upsert(input, null),
                () -> storage.batchUpsert(new BatchInput(DOMAIN, List.of(input), false), null),
                () -> storage.delete(new DeleteInput(DOMAIN, Kind.PANEL, "panel", 7, false, null, null, List.of(), false), null))) {
            assertEquals(org.springframework.http.HttpStatus.CONFLICT,
                    assertThrows(ResponseStatusException.class, write).getStatusCode());
        }
        verify(store, never()).find(eq(key), anyBoolean(), anyBoolean());

        when(store.find(key, false, false)).thenReturn(row(Kind.PANEL, "panel", 7));
        when(store.find(key, true, true)).thenReturn(row(Kind.PANEL, "panel", 8));
        var updated = storage.batchUpsertForMarket(new BatchInput(DOMAIN, List.of(input), false), null, instanceId);
        assertEquals(8, updated.records().getFirst().revision());
        verify(marketInstallations).requireProductWrite(DOMAIN, "PANEL", "panel", instanceId);
    }

    @Test
    void aMarketOwnerCanUpgradeAndDeleteItsPanelWhileOrdinaryAndForeignWritesAreDenied() {
        var instanceId = java.util.UUID.randomUUID();
        String id = "panel-managed";
        var installation = mock(MarketInstallationStore.Installation.class);
        when(installation.instanceId()).thenReturn(instanceId);
        when(marketInstallations.findByProduct(DOMAIN, "PANEL", id)).thenReturn(List.of(installation));
        when(marketInstallations.blocksProductWrite(eq(DOMAIN), eq("PANEL"), eq(id), nullable(java.util.UUID.class)))
                .thenCallRealMethod();
        doCallRealMethod().when(marketInstallations).requireProductWrite(eq(DOMAIN), eq("PANEL"), eq(id),
                nullable(java.util.UUID.class));
        var key = key(Kind.PANEL, id);
        var previous = row(Kind.PANEL, id, 7);
        when(store.find(key, false, false)).thenReturn(previous);
        when(store.find(key, true, true)).thenReturn(row(Kind.PANEL, id, 8));

        var authorizationStore = new io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore(
                mock(org.springframework.jdbc.core.JdbcTemplate.class), null);
        var realAuthorization = new AuthorizationService(null, authorizationStore,
                new io.ontomato.dataengine.service.authorization.ManagementOperations(List.of(new ObjectSave())), null, null);
        var realStorage = new GovernedProductStorageService(store, new TransactionTemplate(manager), builtins,
                platformPackages, realAuthorization, policies, apps, audit, marketInstallations);
        org.springframework.test.util.ReflectionTestUtils.setField(authorizationStore, "products", realStorage);
        org.springframework.test.util.ReflectionTestUtils.setField(authorizationStore, "installations", marketInstallations);
        when(apps.panelUsesByPanel(DOMAIN, id)).thenReturn(new ApplicationCatalog.PanelUsers(List.of(), List.of()));
        var actor = new SubjectContext(new VerifiedIdentity(DOMAIN, previous.ownerId(), CredentialLimit.UNRESTRICTED),
                new AuthorizationTypes.RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true),
                Map.of(), Set.of(), Set.of());
        var target = new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.PANEL, id);
        assertFalse(realAuthorization.decide(actor, new ObjectAccess(target, AuthorizationTypes.Verb.EDIT,
                GovernedProductStorageService.authorizationFacts(previous))).allowed());

        var input = write(Kind.PANEL, id, 7, null, true);
        var removal = new DeleteInput(DOMAIN, Kind.PANEL, id, 7, false, null, null, List.of(), true);
        assertThrows(ResponseStatusException.class, () -> realStorage.upsert(input, actor));
        assertThrows(ResponseStatusException.class, () -> realStorage.delete(removal, actor));
        assertThrows(ResponseStatusException.class, () -> realStorage.batchUpsertForMarket(
                new BatchInput(DOMAIN, List.of(input), true), actor, java.util.UUID.randomUUID()));

        assertEquals(8, realStorage.batchUpsertForMarket(new BatchInput(DOMAIN, List.of(input), true), actor, instanceId)
                .records().getFirst().revision());
        realStorage.requireDeleteAuthorized(DOMAIN, new Target(Kind.PANEL, id), actor, instanceId);
        assertEquals(id, realStorage.delete(removal, actor, instanceId).deleted().getFirst().id());
    }

    @Test
    void sharedIdSpaceAndReservedPrefixRejectCreates() {
        when(store.sharedIdTaken(key(Kind.PANEL, "taken"))).thenReturn(true);
        for (var id : List.of("taken", "builtin-product-unused")) {
            var conflict = assertThrows(GovernedProductStorageService.Conflict.class,
                    () -> storage.upsert(write(Kind.PANEL, id, 0, null, false), null));
            assertEquals("ID_CONFLICT", conflict.code);
        }
        verifyNoInteractions(audit, policies);
    }

    @Test
    void updateChecksTheActualRevisionAndPreservesOwner() {
        String id = "p".repeat(200);
        var key = key(Kind.PANEL, id);
        when(store.find(key, false, false)).thenReturn(row(Kind.PANEL, id, 7));
        var stale = assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.upsert(write(Kind.PANEL, id, 6, null, false), null));
        assertEquals("REVISION_CONFLICT", stale.code);

        var updated = row(Kind.PANEL, id, 8);
        when(store.find(key, true, true)).thenReturn(updated);
        assertEquals(new UpsertResult(updated, false),
                storage.upsert(write(Kind.PANEL, id, 7, null, false), null));
        verify(store).update(key, "owner", null, "Definition", "ACTIVE", "{}");
        verify(store).replaceReferences(key, List.of(MEMBER));
        verify(audit).save(argThat(event -> AuditLog.OPERATION_UPD.equals(event.getOperation())
                && id.equals(event.getDescription())), eq(DOMAIN));
    }

    @Test
    void persistsInterfaceReferenceKindWithoutLoss() throws Exception {
        var key = key(Kind.PROJECTION, "facility-view");
        List<Reference> references = List.of(
                new Reference(TargetKind.INTERFACE, "Facility", "projection.interface"));
        var stored = new StoredRecord(DOMAIN, Kind.PROJECTION, "facility-view", "owner", "Facility view",
                "ACTIVE", 1, "1", TIME, TIME, new com.fasterxml.jackson.databind.ObjectMapper().readTree("{}"),
                references);
        when(store.find(key, false, false)).thenReturn(null);
        when(store.find(key, true, true)).thenReturn(stored);
        var input = new UpsertInput(DOMAIN, Kind.PROJECTION, "facility-view", "owner", "Facility view",
                "ACTIVE", 0, new com.fasterxml.jackson.databind.ObjectMapper().readTree("{}"), references,
                null, false);

        assertEquals(new UpsertResult(stored, true), storage.upsert(input, null));

        verify(store).insert(eq(key), eq("owner"), isNull(), eq("Facility view"), eq("ACTIVE"), eq(1),
                any(String.class), isNull(), isNull(), eq(false));
        verify(store).replaceReferences(key, references);
    }

    @Test
    void batchUsesOneTransactionAndRollsBackTheEarlierPublicationAndAuditOnConflict() {
        var key = key(Kind.PANEL, "panel");
        when(authorization.decide(eq(subject), any(Management.class))).thenReturn(new Decision(true, null, null));
        when(store.find(key, true, true)).thenReturn(row(Kind.PANEL, "panel", 1));
        when(store.sharedIdTaken(key(Kind.PROJECTION, "conflict"))).thenReturn(true);
        var input = new BatchInput(DOMAIN, List.of(
                write(Kind.PANEL, "panel", 0, new FirstPublication("policy", "policy-1"), false),
                write(Kind.PROJECTION, "conflict", 0, null, false)), true);

        assertEquals("ID_CONFLICT", assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.batchUpsert(input, subject)).code);
        var ordered = inOrder(store, policies, audit, manager);
        ordered.verify(store).lockDomain(DOMAIN);
        ordered.verify(store).insert(key, "editor", null, "Definition", "ACTIVE", 1, "{}", null, null, false);
        ordered.verify(policies).firstPublication(eq(subject), eq(new AuthorizationTypes.ObjectTarget(
                DOMAIN, AuthorizationTypes.Kind.PANEL, "panel")), eq(new AuthorizationTypes.OwnerFacts(
                "editor", AuthorizationTypes.DefinitionState.DRAFT)),
                eq(new AuthorizationPolicies.Selection(AuthorizationPolicies.Audience.policy, "policy-1")));
        ordered.verify(store).replaceReferences(key, List.of(MEMBER));
        ordered.verify(audit).save(argThat(event -> AuditLog.OPERATION_ADD.equals(event.getOperation())), eq(DOMAIN));
        ordered.verify(manager).rollback(tx);
        verify(manager, never()).commit(any());
    }

    @Test
    void frameAndEntryUsesBlockPanelDeletionEvenWithIgnoredSourceRecords() {
        when(store.find(key(Kind.PANEL, "panel"), false, false)).thenReturn(row(Kind.PANEL, "panel", 3));
        when(store.referring(new UsedByInput(DOMAIN, TargetKind.PANEL, "panel", false)))
                .thenReturn(List.of(row(Kind.OBJECT_DETAIL, "Example", 1)));
        var names = Map.of("en", "Application");
        when(apps.panelUsesByPanel(DOMAIN, "panel")).thenReturn(new PanelUsers(
                List.of(new PanelUseLocation("app", names, "home", "/home")),
                List.of(new PanelFrameUse("frame-app", names))));

        var failure = assertThrows(GovernedProductStorageService.Conflict.class, () -> storage.delete(
                new DeleteInput(DOMAIN, Kind.PANEL, "panel", 3, false, null, null,
                        List.of(new Target(Kind.OBJECT_DETAIL, "Example")), false), null));
        assertEquals("OBJECT_IN_USE", failure.code);
        assertEquals(List.of(new ApplicationUse("app", names, "home", "/home")), failure.usedBy.applications());
        assertEquals(List.of(new FrameUse("frame-app", names)), failure.usedBy.frames());
        assertEquals(HiddenCounts.ZERO, failure.usedBy.hiddenCounts());
        assertTrue(failure.usedBy.objectDetails().isEmpty());
        verify(store, never()).delete(any());
        verifyNoInteractions(policies, audit);
    }

    @Test
    void usedByMergesBuiltinAndCrossDomainStoredSources() {
        var input = new UsedByInput(null, TargetKind.OBJECT_TYPE, "Example", true);
        when(store.referring(input)).thenReturn(List.of(row(Kind.OBJECT_DETAIL, "Example", 1),
                new StoredRecord("other-domain", Kind.PROJECTION, "shared", "owner", "Other", "ACTIVE",
                        1, "10", TIME, TIME, null, null)));
        var uses = storage.usedBy(input);
        assertEquals(List.of(new ProductUse(null, "builtin-product-example", "Fixed", true)), uses.panels());
        assertEquals(List.of(new ProductUse("other-domain", "shared", "Other", false)), uses.projections());
        assertEquals(List.of(new ObjectDetailUse(DOMAIN, "Example")), uses.objectDetails());
        assertEquals(HiddenCounts.ZERO, uses.hiddenCounts());
    }

    @Test
    void cascadeOnlyRetiresExclusiveEditableProjectionsInThePanelDomainAndReportsRetainedWithoutEdit() {
        var panel = row(Kind.PANEL, "panel", 3, List.of(MEMBER,
                new Reference(TargetKind.PROJECTION, "shared", "member.projection"),
                new Reference(TargetKind.PROJECTION, "locked", "member.projection"),
                new Reference(TargetKind.PROJECTION, "excluded", "member.projection"),
                new Reference(TargetKind.PROJECTION, "unconfirmed", "member.projection"),
                new Reference(TargetKind.PROJECTION, "builtin-product-fixed", "member.projection")));
        when(store.find(panel.key(), false, true)).thenReturn(panel);
        when(apps.panelUsesByPanel(DOMAIN, "panel")).thenReturn(new PanelUsers(List.of(), List.of()));
        for (var id : List.of("projection", "shared", "locked", "excluded", "unconfirmed")) {
            when(store.find(key(Kind.PROJECTION, id), false, false)).thenReturn(row(Kind.PROJECTION, id, 1));
            when(store.referring(new UsedByInput(DOMAIN, TargetKind.PROJECTION, id, false)))
                    .thenReturn(id.equals("shared") ? List.of(panel, row(Kind.PANEL, "other", 1)) : List.of(panel));
        }
        when(authorization.decide(eq(subject), any(ObjectAccess.class))).thenAnswer(call -> {
            ObjectAccess access = call.getArgument(1);
            return new Decision(!"locked".equals(access.target().id()), null, null);
        });

        var deleted = storage.delete(new DeleteInput(DOMAIN, Kind.PANEL, "panel", 3, true,
                List.of("projection", "shared", "locked", "excluded"), List.of("excluded"), null, true), subject);
        assertEquals(List.of(new Deleted(Kind.PROJECTION, "projection", 1), new Deleted(Kind.PANEL, "panel", 3)),
                deleted.deleted());
        assertEquals(List.of("locked"), deleted.retainedProjectionIdsWithoutEdit());
        verify(policies).retireObject(new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.PROJECTION, "projection"));
        verify(store, never()).delete(key(Kind.PROJECTION, "locked"));
        verify(store, never()).delete(key(Kind.PROJECTION, "shared"));
        verify(store, never()).delete(key(Kind.PROJECTION, "excluded"));
        verify(store, never()).delete(key(Kind.PROJECTION, "unconfirmed"));
        verify(manager).commit(tx);
    }

    @Test
    void deleteRefusesUnauthorizedEditorBeforeRetiringGrants() {
        when(store.find(key(Kind.PROJECTION, "p"), false, false)).thenReturn(row(Kind.PROJECTION, "p", 3));
        when(authorization.decide(eq(subject), any(ObjectAccess.class))).thenReturn(new Decision(false, "DENIED", "Denied"));
        assertEquals(403, assertThrows(ResponseStatusException.class, () -> storage.delete(
                new DeleteInput(DOMAIN, Kind.PROJECTION, "p", 3, false, null, null, null, true), subject)).getStatusCode().value());
        verifyNoInteractions(policies, audit);
    }

    @Test
    void getUsesStorageVersionAndOnlyRequestsChangedBodies() {
        var one = row(Kind.PANEL, "one", 3);
        var two = row(Kind.PANEL, "two", 3);
        when(store.byIds(DOMAIN, Kind.PANEL, List.of("one", "two"), false, false)).thenReturn(List.of(one, two));
        when(store.byIds(DOMAIN, Kind.PANEL, List.of("two"), true, true)).thenReturn(List.of(two));
        var result = storage.get(new GetInput(DOMAIN, Kind.PANEL, List.of("one", "two"),
                Map.of("one", new KnownRevision(3, "101"), "two", new KnownRevision(3, "100")), true));
        assertEquals(List.of("one"), result.unchangedIds());
        assertEquals(List.of(two), result.items());
    }

    @Test
    void registeredChecksExactKindAndDomain() {
        when(store.existsDomain(key(Kind.COMPONENT, "custom"))).thenReturn(true);
        assertTrue(storage.registered(DOMAIN, Kind.PANEL, "builtin-product-example"));
        assertFalse(storage.registered(DOMAIN, Kind.PROJECTION, "builtin-product-example"));
        assertTrue(storage.registered(DOMAIN, Kind.COMPONENT, "@ontomato/sdk:AgentChat"));
        assertFalse(storage.registered(DOMAIN, Kind.COMPONENT, "@ontomato/sdk:Unknown"));
        assertTrue(storage.registered(DOMAIN, Kind.COMPONENT, "custom"));
        assertFalse(storage.registered("another", Kind.COMPONENT, "custom"));
    }

    @Test
    void createsPlatformAgentsWithoutAnOwnerAndPreservesTheOwnerOnAuthorizedUpdates() {
        var key = key(Kind.AGENT, "preset");
        var input = new UpsertInput(DOMAIN, Kind.AGENT, key.id(), null, "Preset", "ACTIVE", 0, JSON.createObjectNode(),
                List.of(), null, false);
        var preset = new StoredRecord(DOMAIN, Kind.AGENT, key.id(), null, "Preset", "ACTIVE",
                1, "101", TIME, TIME, JSON.createObjectNode(), List.of());
        when(store.find(key, true, true)).thenReturn(preset);

        assertEquals(new UpsertResult(preset, true), storage.upsert(input, null));
        verify(store).insert(key, null, null, "Preset", "ACTIVE", 1, "{}", null, null, false);

        when(store.find(key, false, false)).thenReturn(preset);
        when(authorization.decide(subject, new Management(ObjectSave.AGENT))).thenReturn(new Decision(true, null, null));
        var access = new ObjectAccess(new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.AGENT, key.id()),
                AuthorizationTypes.Verb.EDIT, new AuthorizationTypes.OwnerFacts(null, AuthorizationTypes.DefinitionState.PUBLISHED));
        when(authorization.decide(subject, access)).thenReturn(new Decision(true, null, null));
        storage.upsert(write(Kind.AGENT, key.id(), 1, null, true), subject);
        verify(store).update(key, null, null, "Definition", "ACTIVE", "{}");
    }

    @Test
    void userAuthorizedAgentCreationRequiresAnActingOwner() {
        when(authorization.decide(eq(subject), any(Management.class))).thenReturn(new Decision(true, null, null));
        var input = new UpsertInput(DOMAIN, Kind.AGENT, "agent", null, "Agent", "ACTIVE", 0, JSON.createObjectNode(),
                List.of(), null, true);
        assertEquals(403, assertThrows(ResponseStatusException.class, () -> storage.upsert(input, subject))
                .getStatusCode().value());
        verify(store, never()).insert(any(), any(), any(), any(), anyInt(), any(), any(), any(), anyBoolean());
    }

    @Test
    void projectionAndAgentReferencesBlockAgentAndSkillDeletion() {
        var agent = row(Kind.AGENT, "agent", 1);
        var skill = row(Kind.SKILL, "skill", 1);
        var projection = row(Kind.PROJECTION, "projection", 1);
        when(store.find(agent.key(), false, false)).thenReturn(agent);
        when(store.find(skill.key(), false, false)).thenReturn(skill);
        when(store.referring(new UsedByInput(DOMAIN, TargetKind.AGENT, agent.id(), false))).thenReturn(List.of(projection));
        var skillUses = new UsedByInput(DOMAIN, TargetKind.SKILL, skill.id(), false);
        when(store.referring(skillUses)).thenReturn(List.of(agent));

        var agentConflict = assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.delete(new DeleteInput(DOMAIN, Kind.AGENT, agent.id(), 1, false, null, null, null, false), null));
        assertEquals("OBJECT_IN_USE", agentConflict.code);
        assertEquals(List.of(new ProductUse(DOMAIN, projection.id(), projection.name(), false)), agentConflict.usedBy.projections());
        var skillConflict = assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.delete(new DeleteInput(DOMAIN, Kind.SKILL, skill.id(), 1, false, null, null, null, false), null));
        assertEquals("OBJECT_IN_USE", skillConflict.code);
        assertEquals(List.of(new AgentUse(DOMAIN, agent.id(), agent.name())), skillConflict.usedBy.agents());
        assertEquals(skillConflict.usedBy, storage.usedBy(skillUses));
        verify(store, never()).delete(any());
    }

    @Test
    void deleteAndUsedByFilterReferrersByViewerPermissionAndHideUnauthorizedProjectionNames() {
        var agent = row(Kind.AGENT, "agent", 1);
        var visible = new StoredRecord(DOMAIN, Kind.PROJECTION, "visible-proj", "editor", "Visible Projection", "ACTIVE",
                1, "101", TIME, TIME, null, List.of());
        var secret = new StoredRecord(DOMAIN, Kind.PROJECTION, "secret-proj", "other-user", "Secret Board", "ACTIVE",
                1, "101", TIME, TIME, null, List.of());
        when(store.find(agent.key(), false, false)).thenReturn(agent);
        when(store.referring(new UsedByInput(DOMAIN, TargetKind.AGENT, agent.id(), false))).thenReturn(List.of(visible, secret));
        when(authorization.decide(eq(subject), any(ObjectAccess.class))).thenReturn(new Decision(true, null, null));
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PROJECTION, Set.of(AuthorizationTypes.Verb.USE)))
                .thenReturn(Map.of(AuthorizationTypes.Verb.USE, new ObjectVisibilityRange("editor", Set.of(), false)));

        var conflict = assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.delete(new DeleteInput(DOMAIN, Kind.AGENT, agent.id(), 1, false, null, null, null, true), subject));
        assertEquals("OBJECT_IN_USE", conflict.code);
        assertEquals(List.of(new ProductUse(DOMAIN, "visible-proj", "Visible Projection", false)), conflict.usedBy.projections());
        assertEquals(new HiddenCounts(0, 1, 0, 0), conflict.usedBy.hiddenCounts());

        var inspected = storage.usedBy(new UsedByInput(DOMAIN, TargetKind.AGENT, agent.id(), false, true), subject);
        assertEquals(conflict.usedBy, inspected);
    }

    @Test
    void componentUsedByAndDeleteExpandIndirectPanelsAndFilterByViewer() {
        var component = row(Kind.COMPONENT, "domain-component:1", 2);
        var visibleProj = new StoredRecord(DOMAIN, Kind.PROJECTION, "p-visible", "editor", "Visible Proj", "ACTIVE",
                1, "101", TIME, TIME, null, List.of());
        var hiddenProj = new StoredRecord(DOMAIN, Kind.PROJECTION, "p-hidden", "other", "Hidden Proj", "ACTIVE",
                1, "101", TIME, TIME, null, List.of());
        var directPanel = new StoredRecord(DOMAIN, Kind.PANEL, "panel-direct", "editor", "Direct Panel", "ACTIVE",
                1, "101", TIME, TIME, null, List.of());
        var indirectPanel = new StoredRecord(DOMAIN, Kind.PANEL, "panel-indirect", "other", "Indirect Panel", "ACTIVE",
                1, "101", TIME, TIME, null, List.of());
        when(store.find(component.key(), false, false)).thenReturn(component);
        when(store.referring(new UsedByInput(DOMAIN, TargetKind.COMPONENT, component.id(), false)))
                .thenReturn(List.of(visibleProj, hiddenProj, directPanel));
        when(store.referring(new UsedByInput(DOMAIN, TargetKind.PROJECTION, visibleProj.id(), false)))
                .thenReturn(List.of(directPanel, indirectPanel));
        when(store.referring(new UsedByInput(DOMAIN, TargetKind.PROJECTION, hiddenProj.id(), false)))
                .thenReturn(List.of());
        when(authorization.decide(eq(subject), any(ObjectAccess.class))).thenReturn(new Decision(true, null, null));
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PROJECTION, Set.of(AuthorizationTypes.Verb.USE)))
                .thenReturn(Map.of(AuthorizationTypes.Verb.USE, new ObjectVisibilityRange("editor", Set.of(), false)));
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PANEL, Set.of(AuthorizationTypes.Verb.USE)))
                .thenReturn(Map.of(AuthorizationTypes.Verb.USE, new ObjectVisibilityRange("editor", Set.of(), false)));

        var conflict = assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.delete(new DeleteInput(DOMAIN, Kind.COMPONENT, component.id(), 2, false, null, null, null, true), subject));
        assertEquals(List.of(new ProductUse(DOMAIN, "p-visible", "Visible Proj", false)), conflict.usedBy.projections());
        assertEquals(List.of(new ProductUse(DOMAIN, "panel-direct", "Direct Panel", false)), conflict.usedBy.panels());
        assertEquals(new HiddenCounts(1, 1, 0, 0), conflict.usedBy.hiddenCounts());
    }

    @Test
    void genericWriteBatchAndDeleteBlockDomainPackageMembersByIdAndMembership() {
        String pkgMember = "domain-package:charts:Pie";
        var upsertConflict = assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.upsert(write(Kind.COMPONENT, pkgMember, 0, null, false), null));
        assertEquals("COMPONENT_PACKAGE_MANAGED", upsertConflict.code);

        var deleteConflict = assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.delete(new DeleteInput(DOMAIN, Kind.COMPONENT, pkgMember, 1, false, null, null, null, false), null));
        assertEquals("COMPONENT_PACKAGE_MANAGED", deleteConflict.code);

        // Even a non-standard component ID persisted as a package member is blocked on single write, batch write, and delete.
        when(store.isDomainComponentPackageMember(DOMAIN, "domain-component:owned-by-pkg")).thenReturn(true);
        var panelKey = key(Kind.PANEL, "standalone-panel");
        when(store.find(panelKey, true, true)).thenReturn(row(Kind.PANEL, "standalone-panel", 1));
        var batchConflict = assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.batchUpsert(new BatchInput(DOMAIN, List.of(
                        write(Kind.PANEL, "standalone-panel", 0, null, false),
                        write(Kind.COMPONENT, "domain-component:owned-by-pkg", 1, null, false)), false), null));
        assertEquals("COMPONENT_PACKAGE_MANAGED", batchConflict.code);
        verify(manager, times(3)).rollback(tx);
        verify(manager, never()).commit(any());

        var ownedDelete = assertThrows(GovernedProductStorageService.Conflict.class,
                () -> storage.delete(new DeleteInput(DOMAIN, Kind.COMPONENT, "domain-component:owned-by-pkg", 1, false, null, null, null, false), null));
        assertEquals("COMPONENT_PACKAGE_MANAGED", ownedDelete.code);

        // Platform components cannot be written into domain storage.
        for (String platformId : List.of("@ontomato/sdk:ObjectList", "charts:Pie", "domain-package:Pie")) {
            var idConflict = assertThrows(GovernedProductStorageService.Conflict.class,
                    () -> storage.upsert(write(Kind.COMPONENT, platformId, 0, null, false), null));
            assertEquals("ID_CONFLICT", idConflict.code);
        }
    }

    @Test
    void registeredRecognizesInstalledPlatformComponentPackageMembers() {
        when(platformPackages.existsComponent("chora:Card")).thenReturn(true);
        when(platformPackages.existsComponent("chora:Removed")).thenReturn(false);

        assertTrue(storage.registered(DOMAIN, Kind.COMPONENT, "@ontomato/sdk:AgentChat"));
        assertTrue(storage.registered(DOMAIN, Kind.COMPONENT, "chora:Card"));
        assertFalse(storage.registered(DOMAIN, Kind.COMPONENT, "chora:Removed"));
        assertFalse(storage.registered(DOMAIN, Kind.PANEL, "chora:Card"));
    }

    @Test
    void policyCatalogReadsAuthoritativeDomainBuiltinsAndPlatformPackagesWithLocalization() throws Exception {
        when(store.list(new ListInput(DOMAIN, false, Kind.PANEL, null, null, null, true, false, null)))
                .thenReturn(new ListResult(List.of(
                        new StoredRecord(DOMAIN, Kind.PANEL, "panel-b", "", "Panel B", "ACTIVE", 1, "1", TIME, TIME,
                                JSON.readTree("{\"content\":{\"messages\":{\"zh-CN\":{\"panel.name\":\"审批面板\"},\"en\":{\"panel.name\":\"Approval\"}}}}"),
                                null),
                        new StoredRecord(DOMAIN, Kind.PANEL, "panel-a", "owner-1", "Alpha Panel", "ACTIVE", 1, "1", TIME, TIME,
                                JSON.readTree("{\"name\":\"Alpha Panel\",\"description\":\"First\"}"), null)), 2));
        when(store.list(new ListInput(DOMAIN, false, Kind.PROJECTION, null, null, null, true, false, null)))
                .thenReturn(new ListResult(List.of(
                        new StoredRecord(DOMAIN, Kind.PROJECTION, "proj-1", "owner-2", "Orders", "ACTIVE", 1, "1", TIME, TIME,
                                JSON.readTree("{\"names\":{\"zh-CN\":\"订单投影\",\"en\":\"Order Projection\"},\"description\":\"Orders\"}"),
                                null)), 1));
        when(store.list(new ListInput(DOMAIN, false, Kind.COMPONENT, null, null, null, true, false, null)))
                .thenReturn(new ListResult(List.of(
                        new StoredRecord(DOMAIN, Kind.COMPONENT, "domain-component:badge", "owner-3", "Status Badge", "ACTIVE", 1, "1", TIME, TIME,
                                JSON.readTree("{\"name\":\"Status Badge\",\"description\":\"Custom badge\"}"), null),
                        new StoredRecord(DOMAIN, Kind.COMPONENT, "domain-package:@acme/local:Card", "owner-4", "@acme/local:Card", "ACTIVE", 1, "1", TIME, TIME,
                                JSON.readTree("{\"delivery\":\"domain-package\",\"packageName\":\"@acme/local\",\"declarationId\":\"@acme/local:Card\",\"digest\":\"abc\"}"),
                                null)), 2));
        when(platformPackages.listComponentIds()).thenReturn(List.of("chora:Card"));

        var domainOnly = storage.policyCatalog(new PolicyCatalogInput(DOMAIN, "zh-CN", false));
        assertEquals(List.of(
                new PolicyCatalogItem("panel-a", "Alpha Panel", "First", "owner-1"),
                new PolicyCatalogItem("panel-b", "审批面板", null, null)), domainOnly.panels());
        assertEquals(List.of(
                new PolicyCatalogItem("proj-1", "订单投影", "Orders", "owner-2")), domainOnly.projections());
        assertEquals(List.of(
                new PolicyCatalogItem("domain-package:@acme/local:Card", "domain-package:@acme/local:Card", null, "owner-4"),
                new PolicyCatalogItem("domain-component:badge", "Status Badge", "Custom badge", "owner-3")), domainOnly.components());

        var withDistribution = storage.policyCatalog(new PolicyCatalogInput(DOMAIN, "en", true));
        assertEquals(List.of(
                new PolicyCatalogItem("panel-a", "Alpha Panel", "First", "owner-1"),
                new PolicyCatalogItem("panel-b", "Approval", null, null),
                new PolicyCatalogItem("builtin-product-example", "Fixed", null, null)), withDistribution.panels());
        assertEquals(List.of(
                new PolicyCatalogItem("proj-1", "Order Projection", "Orders", "owner-2")), withDistribution.projections());
        assertEquals(List.of(
                new PolicyCatalogItem("@ontomato/sdk:AgentChat", "AgentChat", null, null),
                new PolicyCatalogItem("chora:Card", "chora:Card", null, null),
                new PolicyCatalogItem("domain-package:@acme/local:Card", "domain-package:@acme/local:Card", null, "owner-4"),
                new PolicyCatalogItem("domain-component:badge", "Status Badge", "Custom badge", "owner-3")),
                withDistribution.components());
    }

    @Test
    void marketSkillSaveDeleteAndOrdinarySyncRunInTransactions() throws Exception {
        String skillMd = java.util.Base64.getEncoder().encodeToString("---\nname: demo-skill\ndescription: Demo\n---\n# Demo\n".getBytes(java.nio.charset.StandardCharsets.UTF_8));
        var definition = JSON.readTree("{\"files\":[{\"path\":\"SKILL.md\",\"content\":\"" + skillMd + "\"}]}");
        var key = key(Kind.SKILL, "demo-skill");
        var storedV1 = new StoredRecord(DOMAIN, Kind.SKILL, "demo-skill", "editor", "Demo", "ACTIVE", 1,
                "101", TIME, TIME, definition, List.of());
        var instanceId = java.util.UUID.randomUUID();
        var artifact = new MarketInstallationStore.PackageFacts(instanceId, "example:skill:demo", "Demo Skill",
                "1.0.0", "^5.0.0", "sha256:" + "a".repeat(64), "public", "file", Map.of());

        when(store.find(key, false, false)).thenReturn(null);
        when(store.find(key, true, true)).thenReturn(storedV1);
        when(marketInstallations.findByProduct(DOMAIN, "SKILL", "demo-skill")).thenReturn(List.of());
        when(marketInstallations.findByMarketId(DOMAIN, artifact.id())).thenReturn(List.of());
        when(marketInstallations.create(any())).thenAnswer(call -> call.getArgument(0));

        var saved = storage.marketSaveSkill(new GovernedProductStorageService.MarketSkillSaveInput(
                DOMAIN, "demo-skill", "editor", "Demo", 0, definition, artifact), subject);
        assertEquals(instanceId, saved.installation().instanceId());
        assertEquals("SKILL", saved.installation().facts().products().getFirst().kind());
        assertEquals("demo-skill", saved.installation().facts().products().getFirst().id());

        // Deleting a market skill referenced by an agent is blocked with 409 OBJECT_IN_USE
        when(marketInstallations.get(DOMAIN, instanceId)).thenReturn(saved.installation());
        when(store.find(key, false, false)).thenReturn(storedV1);
        var agentRow = new StoredRecord(DOMAIN, Kind.AGENT, "agent-1", "owner", "Analyst", "ACTIVE", 1,
                "102", TIME, TIME, null, List.of());
        when(store.referring(new UsedByInput(DOMAIN, TargetKind.SKILL, "demo-skill", false))).thenReturn(List.of(agentRow));
        var inUse = assertThrows(GovernedProductStorageService.Conflict.class, () -> storage.marketDeleteSkill(
                new GovernedProductStorageService.MarketSkillDeleteInput(DOMAIN, instanceId, "demo-skill", 1), subject));
        assertEquals("OBJECT_IN_USE", inUse.code);
        assertEquals("agent-1", inUse.usedBy.agents().getFirst().id());
        verify(marketInstallations, never()).delete(DOMAIN, instanceId);

        // Once unreferenced, marketDeleteSkill removes skill and installation in the same transaction
        when(store.referring(new UsedByInput(DOMAIN, TargetKind.SKILL, "demo-skill", false))).thenReturn(List.of());
        storage.marketDeleteSkill(new GovernedProductStorageService.MarketSkillDeleteInput(DOMAIN, instanceId, "demo-skill", 1), subject);
        verify(marketInstallations).delete(DOMAIN, instanceId);

        // Ordinary management-page upsert and delete of a SKILL synchronize by clearing any stale market installation
        storage.upsert(new UpsertInput(DOMAIN, Kind.SKILL, "demo-skill", "editor", "Demo", "ACTIVE", 1,
                definition, List.of(), null, false), null);
        storage.delete(new DeleteInput(DOMAIN, Kind.SKILL, "demo-skill", 1, false, null, null, List.of(), false), null);
        verify(marketInstallations, times(2)).deleteByProduct(DOMAIN, "SKILL", "demo-skill");
        verify(marketInstallations, never()).requireProductWrite(eq(DOMAIN), eq("SKILL"), eq("demo-skill"), any());
    }

    @Test
    void ownerAppCannotClaimExistingStandaloneOrForeignProduct() {
        var standaloneKey = key(Kind.PANEL, "ext-panel");
        var standalone = new StoredRecord(DOMAIN, Kind.PANEL, "ext-panel", "owner", List.of(), List.of(), null,
                "External", "ACTIVE", 1, "101", TIME, TIME, null, List.of());
        when(store.find(standaloneKey, false, false)).thenReturn(standalone);
        when(authorization.decide(eq(subject), any())).thenReturn(new Decision(true, null, null));

        var claimStandalone = new UpsertInput(DOMAIN, Kind.PANEL, "ext-panel", "editor", "app-a", "External", "ACTIVE",
                1, JSON.createObjectNode(), List.of(), null, true);
        assertEquals("RESOURCE_NOT_OWNED_BY_APP",
                assertThrows(GovernedProductStorageService.Conflict.class, () -> storage.upsert(claimStandalone, subject)).code);

        var ownedByB = new StoredRecord(DOMAIN, Kind.PANEL, "owned-b", "owner", List.of(), List.of(), "app-b",
                "Owned", "ACTIVE", 1, "101", TIME, TIME, null, List.of());
        when(store.find(key(Kind.PANEL, "owned-b"), false, false)).thenReturn(ownedByB);
        var claimForeign = new UpsertInput(DOMAIN, Kind.PANEL, "owned-b", "editor", "app-a", "Owned", "ACTIVE",
                1, JSON.createObjectNode(), List.of(), null, true);
        assertEquals("RESOURCE_OWNED_BY_ANOTHER_APP",
                assertThrows(GovernedProductStorageService.Conflict.class, () -> storage.upsert(claimForeign, subject)).code);
    }

    @Test
    void ordinaryUpsertCannotAttachAProductToAnApplicationThatDoesNotExist() {
        when(authorization.decide(eq(subject), any())).thenReturn(new Decision(true, null, null));
        var input = new UpsertInput(DOMAIN, Kind.PANEL, "new-panel", "editor", "app-missing", "New", "ACTIVE",
                0, JSON.createObjectNode(), List.of(), null, true);
        var failure = assertThrows(ResponseStatusException.class, () -> storage.upsert(input, subject));
        assertEquals(403, failure.getStatusCode().value());
        verify(store, never()).insert(any(), any(), any(), any(), any(), anyInt(), any(), any(), any(), anyBoolean());
    }

    @Test
    void applicationPublicationRejectsAnUnchangedStandalonePanel() {
        var id = "standalone";
        when(store.find(key(Kind.PANEL, id), false, false)).thenReturn(row(Kind.PANEL, id, 1));
        var failure = assertThrows(GovernedProductStorageService.Conflict.class, () ->
                storage.publishApplicationProducts(DOMAIN, "app-a", List.of(), List.of(new Target(Kind.PANEL, id)), subject));
        assertEquals(409, failure.status().value());
        assertEquals("RESOURCE_NOT_OWNED_BY_APP", failure.code);
    }

    @Test
    void sourcePublicationRollsBackApplicationAndProductWritesOnOwnershipConflict() throws Exception {
        var connection = mock(Connection.class);
        var source = mock(DataSource.class);
        when(source.getConnection()).thenReturn(connection);
        when(connection.getAutoCommit()).thenReturn(true);
        var transactions = new TransactionTemplate(new DataSourceTransactionManager(source));
        var products = new GovernedProductStorageService(store, transactions, builtins, platformPackages,
                authorization, policies, apps, audit, marketInstallations);
        var identity = mock(SaTokenIdentityService.class);
        var user = mock(User.class);
        when(identity.getCurrentUser()).thenReturn(user);
        when(user.getDomainId()).thenReturn(DOMAIN);
        when(apps.publishValidatedPanelSource(eq("app-a"), any(), eq(user), eq(true), any(), any(), any())).thenAnswer(call -> {
            assertSame(connection, DataSourceUtils.getConnection(source));
            Runnable writeOwned = call.getArgument(5);
            writeOwned.run();
            return new com.alibaba.fastjson2.JSONObject();
        });
        when(apps.productPublicationSubject(user)).thenReturn(subject);
        when(apps.canEditDomainApp(DOMAIN, "app-a", subject)).thenReturn(true);
        when(authorization.decide(subject, ObjectSave.request(AuthorizationTypes.Kind.PANEL)))
                .thenReturn(new Decision(true, null, null));
        var panel = key(Kind.PANEL, "new-panel");
        when(store.insert(eq(panel), eq("editor"), eq("app-a"), anyString(), anyString(), eq(1),
                anyString(), isNull(), isNull(), eq(false))).thenAnswer(call -> {
            assertSame(connection, DataSourceUtils.getConnection(source));
            return 1;
        });
        var standalone = key(Kind.PANEL, "standalone");
        when(store.find(standalone, false, false)).thenReturn(row(Kind.PANEL, "standalone", 1));
        var http = MockMvcBuilders.standaloneSetup(new ApplicationController(apps, identity,
                new WorkbenchServiceAuthentication("test-service"), products, transactions))
                .setControllerAdvice(new ApplicationErrors()).build();

        http.perform(put("/internal/platform/applications/app-a/source-publication?create=true")
                .header(WorkbenchServiceAuthentication.HEADER, "test-service")
                .contentType(MediaType.APPLICATION_JSON).content("""
                        {"registration":{},"validation":{},
                         "products":[{"kind":"PANEL","id":"new-panel","ownerId":"editor","ownerAppId":"app-other",
                                      "expectedRevision":0,"definition":{},"references":[]}],
                         "declaredOwnedTargets":[{"kind":"PANEL","id":"new-panel"},{"kind":"PANEL","id":"standalone"}]}
                        """))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("RESOURCE_NOT_OWNED_BY_APP"));
        var writes = inOrder(apps, store, connection);
        writes.verify(apps).publishValidatedPanelSource(eq("app-a"), any(), eq(user), eq(true), any(), any(), any());
        writes.verify(store).insert(eq(panel), eq("editor"), eq("app-a"), anyString(), anyString(), eq(1),
                anyString(), isNull(), isNull(), eq(false));
        writes.verify(connection).rollback();
        verify(connection, never()).commit();
    }

    @Test
    void deletePreflightUsesInheritedAppAuthorsBeforeOwnershipIsCleared() {
        var target = new Target(Kind.PANEL, "upgraded-panel");
        var row = new StoredRecord(DOMAIN, Kind.PANEL, target.id(), "upgrading-maintainer", List.of(),
                List.of("editor"), "app-a", "Panel", "ACTIVE", 1, "101", TIME, TIME, null, List.of());
        when(store.find(key(Kind.PANEL, target.id()), false, false)).thenReturn(row);
        var edit = new ObjectAccess(new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.PANEL, target.id()),
                AuthorizationTypes.Verb.EDIT, new AuthorizationTypes.OwnerFacts("upgrading-maintainer",
                        AuthorizationTypes.DefinitionState.PUBLISHED, List.of("editor")));
        var instanceId = java.util.UUID.randomUUID();
        when(authorization.decideEdit(subject, edit.target(), edit.ownerFacts(), instanceId)).thenReturn(new Decision(true, null, null));

        storage.requireDeleteAuthorized(DOMAIN, target, subject, instanceId);
        verify(marketInstallations).requireProductWrite(DOMAIN, "PANEL", target.id(), instanceId);
    }

    @Test
    void publishApplicationProductsAlwaysEnforcesProductAuthorizationEvenWhenRequestFlagIsFalse() {
        var panel = new UpsertInput(DOMAIN, Kind.PANEL, "new-panel", "editor", "app-a",
                "Panel", "ACTIVE", 0, JSON.createObjectNode(), List.of(), null, false);
        when(authorization.decide(subject, ObjectSave.request(AuthorizationTypes.Kind.PANEL)))
                .thenReturn(new Decision(false, "FORBIDDEN", "panels.save required"));

        var error = assertThrows(ResponseStatusException.class, () ->
                storage.publishApplicationProducts(DOMAIN, "app-a", List.of(panel), List.of(new Target(Kind.PANEL, "new-panel")), subject));
        assertEquals(403, error.getStatusCode().value());
        verify(store, never()).insert(any(), any(), any(), any(), any(), anyInt(), any(), any(), any(), anyBoolean());
    }

    @Test
    void deletePreauthorizedPreservesRealActorInAuditLog() {
        var target = new Target(Kind.PANEL, "upgraded-panel");
        var row = new StoredRecord(DOMAIN, Kind.PANEL, target.id(), "upgrading-maintainer", List.of(),
                List.of(), null, "Panel", "ACTIVE", 1, "101", TIME, TIME, null, List.of());
        when(store.find(key(Kind.PANEL, target.id()), false, false)).thenReturn(row);
        when(store.referring(any())).thenReturn(List.of());
        when(apps.panelUsesByPanel(DOMAIN, target.id())).thenReturn(new ApplicationCatalog.PanelUsers(List.of(), List.of()));
        var instanceId = java.util.UUID.randomUUID();

        storage.deletePreauthorized(new DeleteInput(DOMAIN, Kind.PANEL, target.id(), null, false, null, null, List.of(target), false),
                subject, instanceId);

        verify(authorization, never()).decide(eq(subject), any(ObjectAccess.class));
        var auditCaptor = org.mockito.ArgumentCaptor.forClass(io.ontomato.dataengine.bean.AuditLog.class);
        verify(audit).save(auditCaptor.capture(), eq(DOMAIN));
        assertEquals("editor", auditCaptor.getValue().getUserId());
    }

    @Test
    void migrateOwnerAppsVerifiesDomainApplicationAndDistinguishesOutcomes() {
        when(store.domainApplicationExists(DOMAIN, "app-a")).thenReturn(true);
        when(store.domainApplicationExists(DOMAIN, "app-gone")).thenReturn(false);
        when(store.find(key(Kind.PANEL, "p-new"), false, false))
                .thenReturn(new StoredRecord(DOMAIN, Kind.PANEL, "p-new", "u1", List.of(), List.of(), null,
                        "P", "ACTIVE", 1, "1", TIME, TIME, null, List.of()));
        when(store.find(key(Kind.PROJECTION, "proj-same"), false, false))
                .thenReturn(new StoredRecord(DOMAIN, Kind.PROJECTION, "proj-same", "u1", List.of(), List.of(), "app-a",
                        "Pr", "ACTIVE", 1, "1", TIME, TIME, null, List.of()));
        when(store.find(key(Kind.PANEL, "p-conflict"), false, false))
                .thenReturn(new StoredRecord(DOMAIN, Kind.PANEL, "p-conflict", "u1", List.of(), List.of(), "app-other",
                        "C", "ACTIVE", 1, "1", TIME, TIME, null, List.of()));
        when(store.find(key(Kind.PANEL, "p-missing"), false, false)).thenReturn(null);

        var result = storage.migrateOwnerApps(new MigrateOwnerAppsInput(DOMAIN, List.of(
                new OwnerAppMigrationItem(Kind.PANEL, "p-new", "app-a"),
                new OwnerAppMigrationItem(Kind.PROJECTION, "proj-same", "app-a"),
                new OwnerAppMigrationItem(Kind.PANEL, "p-conflict", "app-a"),
                new OwnerAppMigrationItem(Kind.PANEL, "p-missing", "app-a"),
                new OwnerAppMigrationItem(Kind.PANEL, "p-new", "app-gone"))));

        assertEquals(List.of(
                new OwnerAppMigrationOutcome(Kind.PANEL, "p-new", "app-a", OwnerAppMigrationStatus.MIGRATED, "app-a"),
                new OwnerAppMigrationOutcome(Kind.PROJECTION, "proj-same", "app-a", OwnerAppMigrationStatus.ALREADY_MATCHED, "app-a"),
                new OwnerAppMigrationOutcome(Kind.PANEL, "p-conflict", "app-a", OwnerAppMigrationStatus.CONFLICT, "app-other"),
                new OwnerAppMigrationOutcome(Kind.PANEL, "p-missing", "app-a", OwnerAppMigrationStatus.ORPHANED, null),
                new OwnerAppMigrationOutcome(Kind.PANEL, "p-new", "app-gone", OwnerAppMigrationStatus.ORPHANED, null)),
                result.outcomes());
        verify(store).setOwnerAppIfNull(key(Kind.PANEL, "p-new"), "app-a");
        verify(store, never()).setOwnerAppIfNull(key(Kind.PANEL, "p-conflict"), "app-a");
    }

    private static Key key(Kind kind, String id) {
        return new Key(DOMAIN, kind, id);
    }

    private static UpsertInput write(Kind kind, String id, Integer revision, FirstPublication publication, boolean enforce) {
        return new UpsertInput(DOMAIN, kind, id, "editor", "Definition", "ACTIVE", revision, JSON.createObjectNode(),
                List.of(MEMBER), publication, enforce);
    }

    private static StoredRecord row(Kind kind, String id, int revision) {
        return row(kind, id, revision, List.of());
    }

    private static StoredRecord row(Kind kind, String id, int revision, List<Reference> edges) {
        return new StoredRecord(DOMAIN, kind, id, "owner", "Definition", "ACTIVE", revision,
                "101", TIME, TIME, null, edges);
    }
}
