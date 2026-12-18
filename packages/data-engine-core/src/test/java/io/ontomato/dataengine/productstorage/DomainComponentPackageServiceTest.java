package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.productstorage.DomainComponentPackageService.*;
import io.ontomato.dataengine.productstorage.DomainComponentPackageStore.MemberRecord;
import io.ontomato.dataengine.productstorage.DomainComponentPackageStore.PackageRecord;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.*;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.server.ResponseStatusException;

class DomainComponentPackageServiceTest {
    private static final String DOMAIN = "dom-a";
    private static final String DIGEST_1 = "1".repeat(64);
    private static final String DIGEST_2 = "2".repeat(64);
    private final ObjectMapper json = new ObjectMapper();
    private final DomainComponentPackageStore packages = mock(DomainComponentPackageStore.class);
    private final GovernedProductStore products = mock(GovernedProductStore.class);
    private final GovernedProductStorageService storage = mock(GovernedProductStorageService.class);
    private final PlatformTransactionManager txManager = mock(PlatformTransactionManager.class);
    private final SimpleTransactionStatus txStatus = new SimpleTransactionStatus();
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final AuthorizationPolicies policies = mock(AuthorizationPolicies.class);
    private final JdbcAuthorizationStore grants = mock(JdbcAuthorizationStore.class);
    private final MarketInstallationStore installations = mock(MarketInstallationStore.class);
    private final AuditLogDao audit = mock(AuditLogDao.class);
    private final DomainComponentPackageService service = new DomainComponentPackageService(
            packages, products, storage, new TransactionTemplate(txManager), authorization, policies,
            grants, installations, audit, json);
    private final SubjectContext subject = new SubjectContext(
            new VerifiedIdentity(DOMAIN, "editor", CredentialLimit.UNRESTRICTED),
            null, Map.of(), Set.of(), Set.of());

    DomainComponentPackageServiceTest() {
        when(txManager.getTransaction(any())).thenReturn(txStatus);
    }

    @Test
    void prepareRequiresSaveAndAllMemberEditAndReturnsNotFoundForMissingDelete() throws Exception {
        // Install when missing -> requires components.save, returns current: null
        when(authorization.decide(subject, ObjectSave.request(AuthorizationTypes.Kind.COMPONENT)))
                .thenReturn(new Decision(false, "MANAGEMENT_FORBIDDEN", "No save permission"));
        var deniedSave = assertThrows(Failure.class,
                () -> service.prepare(new PrepareInput(DOMAIN, "charts", "install", null), subject));
        assertEquals(HttpStatus.FORBIDDEN, deniedSave.status);
        assertEquals("MANAGEMENT_FORBIDDEN", deniedSave.code);

        when(authorization.decide(subject, ObjectSave.request(AuthorizationTypes.Kind.COMPONENT)))
                .thenReturn(new Decision(true, null, null));
        assertNull(service.prepare(new PrepareInput(DOMAIN, "charts", "install", null), subject).current());

        // Delete when missing -> 404 COMPONENT_PACKAGE_NOT_FOUND
        var missing = assertThrows(Failure.class,
                () -> service.prepare(new PrepareInput(DOMAIN, "charts", "delete", null), subject));
        assertEquals(HttpStatus.NOT_FOUND, missing.status);
        assertEquals("COMPONENT_PACKAGE_NOT_FOUND", missing.code);

        // Existing package with 2 members; user only has EDIT on first member -> 403 OBJECT_FORBIDDEN
        var existing = new PackageRecord(DOMAIN, "charts", "1.0.0", DIGEST_1, sampleRelease(DIGEST_1));
        var m1 = new MemberRecord(DOMAIN, "charts", "domain-package:charts:Pie", "charts:Pie", "owner1", 1, List.of("dist/pie.js"));
        var m2 = new MemberRecord(DOMAIN, "charts", "domain-package:charts:Bar", "charts:Bar", "owner2", 1, List.of("dist/bar.js"));
        when(packages.findPackage(DOMAIN, "charts")).thenReturn(existing);
        when(packages.findMembersByPackage(DOMAIN, "charts")).thenReturn(List.of(m1, m2));
        when(authorization.decidePackageMemberEdit(eq(subject),
                eq(new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.COMPONENT, "domain-package:charts:Pie")),
                any(), isNull()))
                .thenReturn(new Decision(true, null, null));
        when(authorization.decidePackageMemberEdit(eq(subject),
                eq(new AuthorizationTypes.ObjectTarget(DOMAIN, AuthorizationTypes.Kind.COMPONENT, "domain-package:charts:Bar")),
                any(), isNull()))
                .thenReturn(new Decision(false, "OBJECT_FORBIDDEN", "No edit on Bar"));

        var partialInstall = assertThrows(Failure.class,
                () -> service.prepare(new PrepareInput(DOMAIN, "charts", "install", null), subject));
        assertEquals(HttpStatus.FORBIDDEN, partialInstall.status);
        assertEquals("OBJECT_FORBIDDEN", partialInstall.code);

        var partialDelete = assertThrows(Failure.class,
                () -> service.prepare(new PrepareInput(DOMAIN, "charts", "delete", null), subject));
        assertEquals(HttpStatus.FORBIDDEN, partialDelete.status);
        assertEquals("OBJECT_FORBIDDEN", partialDelete.code);
    }

    @Test
    void saveValidatesMetadataAndRollsBackEntireTransactionWhenPolicyFails() throws Exception {
        var release = sampleRelease(DIGEST_1);
        var files = Map.of(
                "dist/pie.js", "export const Pie = {};".getBytes(StandardCharsets.UTF_8),
                "dist/bar.js", "export const Bar = {};".getBytes(StandardCharsets.UTF_8),
                "dist/style.css", ".pie{}".getBytes(StandardCharsets.UTF_8));

        // memberFiles missing one declared member -> 400 COMPONENT_PACKAGE_INVALID
        var badMembers = assertThrows(Failure.class, () -> service.save(
                new SaveMetadata(DOMAIN, null, release,
                        Map.of("domain-package:charts:Pie", List.of("dist/pie.js")), null),
                files, subject));
        assertEquals(HttpStatus.BAD_REQUEST, badMembers.status);
        assertEquals("COMPONENT_PACKAGE_INVALID", badMembers.code);

        // memberFiles referencing file not in upload -> 400 COMPONENT_PACKAGE_INVALID
        var missingFile = assertThrows(Failure.class, () -> service.save(
                new SaveMetadata(DOMAIN, null, release,
                        Map.of("domain-package:charts:Pie", List.of("dist/missing.js"),
                                "domain-package:charts:Bar", List.of("dist/bar.js")), null),
                files, subject));
        assertEquals("COMPONENT_PACKAGE_INVALID", missingFile.code);

        // Unauthorized policy publication rolls back transaction
        when(authorization.decide(subject, ObjectSave.request(AuthorizationTypes.Kind.COMPONENT)))
                .thenReturn(new Decision(true, null, null));
        var metadata = new SaveMetadata(DOMAIN, null, release,
            Map.of("domain-package:charts:Pie", List.of("dist/pie.js", "dist/style.css"),
                   "domain-package:charts:Bar", List.of("dist/bar.js", "dist/style.css")),
            new PublicationAccess("policy", "pol-1"));
        var management = new PlatformRefusalException(HttpStatus.FORBIDDEN, "MANAGEMENT_FORBIDDEN",
            "Missing authorization.policies.change", Map.of("operation", "authorization.policies.change", "operationLabel", "Change policies"));
        doThrow(management).when(policies).validateFirstPublication(eq(subject), any());
        assertSame(management, assertThrows(PlatformRefusalException.class, () -> service.save(metadata, files, subject)));
        verify(txManager).rollback(txStatus);
        verify(packages, never()).upsertPackage(any(), any(), any(), any(), any());

        doThrow(new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid policy"))
            .when(policies).validateFirstPublication(eq(subject), any());
        var invalid = assertThrows(Failure.class, () -> service.save(metadata, files, subject));
        assertEquals(HttpStatus.BAD_REQUEST, invalid.status);
        assertEquals("INVALID_REQUEST", invalid.code);

        doNothing().when(policies).validateFirstPublication(eq(subject), any());
        var scope = new PlatformRefusalException(HttpStatus.FORBIDDEN, "CREDENTIAL_SCOPE", "Outside credential scope");
        doThrow(scope).when(policies).grantUse(eq(subject), any(), any());
        assertSame(scope, assertThrows(PlatformRefusalException.class, () -> service.save(metadata, files, subject)));
        verify(txManager, times(3)).rollback(txStatus);
    }

    @Test
    void resolveFiltersToApprovedRequestedMembersAndTheirEntriesWithoutLeakingSiblings() throws Exception {
        var release = json.readTree("""
                {
                  "name":"charts","version":"2.0.0","author":"Author","digest":"%s",
                  "entries":{"charts/pie":"dist/pie.js","charts/shared":"dist/shared.js","charts/bar":"dist/bar.js"},
                  "styles":["dist/style.css","dist/bar-only.css"],
                  "components":[
                    {"componentId":"charts:Pie","module":"charts/pie","exportName":"Pie","meaning":"Pie","group":"Geo"},
                    {"componentId":"charts:Bar","module":"charts/bar","exportName":"Bar","meaning":"Bar"}
                  ]
                }
                """.formatted(DIGEST_2));
        var pie = new MemberRecord(DOMAIN, "charts", "domain-package:charts:Pie", "charts:Pie", "owner1", 1,
                List.of("dist/pie.js", "dist/shared.js", "dist/style.css"));
        when(packages.findMembersByIds(DOMAIN, List.of("domain-package:charts:Pie"))).thenReturn(List.of(pie));
        when(authorization.decide(eq(subject), argThat(req -> req instanceof ObjectAccess oa
                && oa.target().id().equals("domain-package:charts:Pie") && oa.verb() == AuthorizationTypes.Verb.USE)))
                .thenReturn(new Decision(true, null, null));
        when(packages.findPackagesByNames(DOMAIN, List.of("charts")))
                .thenReturn(List.of(new PackageRecord(DOMAIN, "charts", "2.0.0", DIGEST_2, release)));

        var result = service.resolve(new ResolveInput(DOMAIN, List.of("domain-package:charts:Pie")), subject);
        assertEquals(1, result.packages().size());
        var resolved = result.packages().getFirst();
        assertEquals("charts", resolved.name());
        assertEquals("2.0.0", resolved.version());
        assertEquals(DIGEST_2, resolved.digest());
        // Keeps Pie's module entry AND transitively imported shared entry, excludes sibling bar entry.
        assertEquals(Map.of("charts/pie", "dist/pie.js", "charts/shared", "dist/shared.js"), resolved.entries());
        assertEquals(List.of("dist/style.css"), resolved.styles());
        assertEquals(1, resolved.components().size());
        assertEquals("charts:Pie", resolved.components().getFirst().get("componentId").asText());
        assertEquals("Geo", resolved.components().getFirst().get("group").asText());
        // Author is excluded from ResolvedDomainPackage wire shape.
        var wire = json.valueToTree(resolved);
        assertFalse(wire.has("author"));
    }

    @Test
    void assetEnforcesUsePermissionDigestMatchAndMemberFileAllowlist() throws Exception {
        var pie = new MemberRecord(DOMAIN, "charts", "domain-package:charts:Pie", "charts:Pie", "owner1", 1,
                List.of("dist/pie.js"));
        var pkg = new PackageRecord(DOMAIN, "charts", "1.0.0", DIGEST_1, sampleRelease(DIGEST_1));
        when(packages.findMember(DOMAIN, "domain-package:charts:Pie")).thenReturn(pie);
        when(packages.findPackage(DOMAIN, "charts")).thenReturn(pkg);

        var subjects = mock(AuthorizationSubjects.class);
        when(subjects.resolveRoles(DOMAIN, "editor")).thenReturn(
                new AuthorizationTypes.RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false));
        var access = new AuthorizationService(subjects, grants, null, null, null);
        var realService = new DomainComponentPackageService(packages, products, storage, new TransactionTemplate(txManager),
                access, policies, grants, installations, audit, json);
        var identity = mock(SaTokenIdentityService.class);
        var user = mock(User.class);
        when(user.isEnable()).thenReturn(true);
        when(user.getId()).thenReturn("editor");
        when(user.getDomainId()).thenReturn(DOMAIN);
        when(identity.getCurrentUser()).thenReturn(user);
        when(identity.workbenchSubjectId(user)).thenReturn("editor");
        var http = MockMvcBuilders.standaloneSetup(new DomainComponentPackageController(
                new WorkbenchServiceAuthentication("test-service"), identity, access, realService, json, null))
                .setControllerAdvice(new BaseControllerAdvice()).build();
        var denied = http.perform(post("/internal/product-storage/component-packages/asset")
                        .header(WorkbenchServiceAuthentication.HEADER, "test-service")
                        .header("Accept-Language", "en")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"domainId":"dom-a","componentId":"domain-package:charts:Pie","digest":"%s","path":"dist/bar.js"}
                                """.formatted(DIGEST_2)))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("OBJECT_FORBIDDEN"))
                .andExpect(jsonPath("$.message").isNotEmpty())
                .andReturn().getResponse();
        var body = json.readTree(denied.getContentAsByteArray());
        assertEquals(json.valueToTree(Map.of("objectKind", "COMPONENT", "objectKindLabel", "Component",
                "verb", "USE", "verbLabel", "Use")), body.get("params"));
        assertFalse(body.toString().contains(pie.componentId()));
        assertFalse(body.toString().contains("dist/bar.js"));

        // Authorized -> stale digest returns 409 REVISION_CONFLICT
        when(authorization.decide(eq(subject), any(ObjectAccess.class)))
                .thenReturn(new Decision(true, null, null));
        var stale = assertThrows(Failure.class, () -> service.asset(
                new AssetInput(DOMAIN, "domain-package:charts:Pie", DIGEST_2, "dist/pie.js"), subject));
        assertEquals(HttpStatus.CONFLICT, stale.status);
        assertEquals("REVISION_CONFLICT", stale.code);

        // Sibling file not in Pie's memberFiles -> 404 COMPONENT_UNAVAILABLE
        var sibling = assertThrows(Failure.class, () -> service.asset(
                new AssetInput(DOMAIN, "domain-package:charts:Pie", DIGEST_1, "dist/bar.js"), subject));
        assertEquals(HttpStatus.NOT_FOUND, sibling.status);
        assertEquals("COMPONENT_UNAVAILABLE", sibling.code);

        // Approved file -> 200 bytes + content type
        when(packages.findFileBytes(DOMAIN, "charts", "dist/pie.js"))
                .thenReturn("export const Pie = 1;".getBytes(StandardCharsets.UTF_8));
        var asset = service.asset(new AssetInput(DOMAIN, "domain-package:charts:Pie", DIGEST_1, "dist/pie.js"), subject);
        assertEquals("export const Pie = 1;", new String(asset.bytes(), StandardCharsets.UTF_8));
        assertEquals("text/javascript;charset=UTF-8", asset.contentType().toString());
    }

    @Test
    void marketSaveDeleteAndOrdinarySyncRunInOwnerTransactions() throws Exception {
        var release = sampleRelease(DIGEST_1);
        var files = Map.of(
                "dist/pie.js", "export const Pie = {};".getBytes(StandardCharsets.UTF_8),
                "dist/bar.js", "export const Bar = {};".getBytes(StandardCharsets.UTF_8),
                "dist/style.css", ".pie{}".getBytes(StandardCharsets.UTF_8));
        var memberFiles = Map.of(
                "domain-package:charts:Pie", List.of("dist/pie.js", "dist/style.css"),
                "domain-package:charts:Bar", List.of("dist/bar.js", "dist/style.css"));
        var instanceId = UUID.randomUUID();
        var artifact = new PackageFacts(instanceId, "example:component-package:charts", "Charts", "1.0.0",
                "^5.0.0", "sha256:" + "a".repeat(64), "public", "file", Map.of());
        when(authorization.decide(eq(subject), eq(ObjectSave.request(AuthorizationTypes.Kind.COMPONENT))))
                .thenReturn(new Decision(true, null, null));
        when(installations.findByProduct(DOMAIN, DomainComponentPackageService.PRODUCT_KIND, "domain-package:charts"))
                .thenReturn(List.of());
        when(installations.findByMarketId(DOMAIN, artifact.id())).thenReturn(List.of());
        when(installations.create(any())).thenAnswer(call -> call.getArgument(0));

        var saved = service.marketSave(new MarketSaveMetadata(DOMAIN, null, release, memberFiles, null, artifact), files, subject);
        assertEquals(instanceId, saved.installation().instanceId());
        assertEquals(3, saved.installation().facts().products().size());
        assertEquals(DomainComponentPackageService.PRODUCT_KIND, saved.installation().facts().products().getFirst().kind());
        assertEquals("domain-package:charts", saved.installation().facts().products().getFirst().id());

        // Different market package trying to take the same native slot -> 409 MARKET_SLOT_CONFLICT
        var foreign = new PackageFacts(UUID.randomUUID(), "other:component-package:charts", "Other", "1.0.0",
                "^5.0.0", "sha256:" + "b".repeat(64), "public", "file", Map.of());
        when(installations.findByProduct(DOMAIN, DomainComponentPackageService.PRODUCT_KIND, "domain-package:charts"))
                .thenReturn(List.of(saved.installation()));
        var conflict = assertThrows(PlatformRefusalException.class, () -> service.marketSave(
                new MarketSaveMetadata(DOMAIN, DIGEST_1, release, memberFiles, null, foreign), files, subject));
        assertEquals("MARKET_SLOT_CONFLICT", conflict.code());

        // Ordinary delete cleans up market installation in the same transaction
        var existing = new PackageRecord(DOMAIN, "charts", "1.0.0", DIGEST_1, release);
        var pie = new MemberRecord(DOMAIN, "charts", "domain-package:charts:Pie", "charts:Pie", "editor", 1, List.of("dist/pie.js"));
        when(packages.findPackage(DOMAIN, "charts")).thenReturn(existing);
        when(packages.findMembersByPackage(DOMAIN, "charts")).thenReturn(List.of(pie));
        when(authorization.decidePackageMemberEdit(eq(subject), any(), any(), isNull()))
                .thenReturn(new Decision(true, null, null));
        service.delete(new DomainComponentPackageService.DeleteInput(DOMAIN, "charts", DIGEST_1), subject);
        verify(installations).deleteByProduct(DOMAIN, DomainComponentPackageService.PRODUCT_KIND, "domain-package:charts");
    }

    private JsonNode sampleRelease(String digest) throws Exception {
        return json.readTree("""
                {
                  "name":"charts","version":"1.0.0","author":"Team","digest":"%s",
                  "entries":{"charts/pie":"dist/pie.js","charts/bar":"dist/bar.js"},
                  "styles":["dist/style.css"],
                  "components":[
                    {"componentId":"charts:Pie","module":"charts/pie","exportName":"Pie","meaning":"Pie chart"},
                    {"componentId":"charts:Bar","module":"charts/bar","exportName":"Bar","meaning":"Bar chart"}
                  ]
                }
                """.formatted(digest));
    }
}
