package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.db.jdbc.AbsJdbcBaseDao;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.dao.sys.impl.SysPostDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRoleDaoJdbcImpl;
import io.ontomato.dataengine.dao.sys.impl.SysRolePostRltDaoJdbcImpl;
import io.ontomato.dataengine.productstorage.DomainComponentPackageService.*;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.authorization.*;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.service.impl.DomainDeletionCleanupRecovery;
import io.ontomato.dataengine.service.impl.JdbcDomainDataCleaner;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import io.ontomato.dataengine.upgrade.AuthorizationSchemaUpgrade;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DataSourceTransactionManager;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Real PostgreSQL verification of atomic domain component package storage, member governance,
 * single-write/batch-write/delete blocking, full-member EDIT authorization, first-publication
 * inheritance, visible and hidden reference protection, runtime resolve/asset isolation, and
 * domain deletion cleanup.
 */
class DomainComponentPackagePostgresTest {
    private static final String DOMAIN_A = "dom-a";
    private static final String DOMAIN_B = "dom-b";
    private static final String DIGEST_V1 = "1".repeat(64);
    private static final String DIGEST_V2 = "2".repeat(64);
    private static final String DIGEST_V3 = "3".repeat(64);

    private final PostgresTestDatabase database = new PostgresTestDatabase();
    private final ObjectMapper json = new ObjectMapper();
    private JdbcTemplate jdbc;
    private TransactionTemplate transactions;
    private JdbcAuthorizationStore authStore;
    private AuthorizationSubjects subjects;
    private AuthorizationService authorization;
    private AuthorizationPolicies policies;
    private GovernedProductStore productStore;
    private GovernedProductStorageService productStorage;
    private DomainComponentPackageStore packageStore;
    private DomainComponentPackageService packageService;
    private DomainMemberPolicy domainMemberPolicy;
    private PlatformEvents platformEvents;
    private DomainDeletionCleanupRecovery cleanupRecovery;

    @BeforeEach
    void open() throws Exception {
        jdbc = database.open();
        transactions = new TransactionTemplate(new DataSourceTransactionManager(database.dataSource()));

        for (Class<? extends Entity> entity : List.of(
                SysDomain.class, SysUser.class, SysDomainMembership.class,
                SysRole.class, SysPost.class, SysRolePostRlt.class, SysRoleUserRlt.class)) {
            jdbc.execute(AbsJdbcBaseDao.get(entity).ddl());
        }
        jdbc.update("INSERT INTO sys_domain(id, name, description) VALUES (?, 'Domain A', '')", DOMAIN_A);
        jdbc.update("INSERT INTO sys_domain(id, name, description) VALUES (?, 'Domain B', '')", DOMAIN_B);

        var postDao = new SysPostDaoJdbcImpl(jdbc);
        var rolePostDao = new SysRolePostRltDaoJdbcImpl(jdbc);
        domainMemberPolicy = new DomainMemberPolicy(jdbc);
        var postSvc = new PostSvcImpl(postDao, null, rolePostDao, domainMemberPolicy);
        new AuthorizationSchemaUpgrade(jdbc, new SysRoleDaoJdbcImpl(jdbc), postSvc, rolePostDao).run();
        new io.ontomato.dataengine.applications.ApplicationCatalogUpgrade(jdbc).afterPropertiesSet();
        GovernedProductStorageSchema.ensureTables(jdbc);

        var auditLogDao = new AuditLogDao();
        ReflectionTestUtils.setField(auditLogDao, "jdbcTemplate", jdbc);
        auditLogDao.initIndex();

        platformEvents = new PlatformEvents(jdbc);
        platformEvents.initialize();
        cleanupRecovery = new DomainDeletionCleanupRecovery(jdbc, null, null);
        cleanupRecovery.initialize();

        authStore = new JdbcAuthorizationStore(jdbc, domainMemberPolicy);
        subjects = mock(AuthorizationSubjects.class);
        var operations = new ManagementOperations(List.of(
                new ObjectSave(),
                () -> List.of(
                        new ManagementOperations.Operation(AuthorizationPolicies.READ, "Read policies", ManagementOperations.Access.READ),
                        new ManagementOperations.Operation(AuthorizationPolicies.CHANGE, "Change policies", ManagementOperations.Access.CHANGE))));
        authorization = new AuthorizationService(subjects, authStore, operations, null, null);
        policies = new AuthorizationPolicies(authStore, operations, authorization, null, null);

        productStore = new GovernedProductStore(jdbc, json);
        var builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(
                new BuiltinProductCatalog.Item(Kind.COMPONENT, "@ontomato/sdk:ObjectList", "ObjectList", null, List.of(), null))));
        var apps = mock(ApplicationCatalog.class);
        when(apps.panelUsesByPanel(org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.any()))
                .thenReturn(new ApplicationCatalog.PanelUsers(List.of(), List.of()));
        var marketInstallations = new MarketInstallationStore(jdbc, json);
        productStorage = new GovernedProductStorageService(
                productStore, transactions, builtins, new PlatformComponentPackageStore(jdbc, json),
                authorization, policies, apps, auditLogDao, marketInstallations);
        AuthorizationStoreTestWiring.connect(authStore, apps, productStorage, marketInstallations);
        packageStore = new DomainComponentPackageStore(jdbc, json);
        packageService = new DomainComponentPackageService(
                packageStore, productStore, productStorage, transactions, authorization, policies,
                authStore, marketInstallations, auditLogDao, json);
    }

    @AfterEach
    void close() {
        database.close();
    }

    @Test
    void fullLifecycleAtomicOverwritePartialEditRefusalSingleWriteBlockHiddenRefProtectionAndDomainDeletion() throws Exception {
        // Set up roles & policies in Domain A:
        // - author: components.save + authorization.policies.change (can install & select policy)
        // - partialEditor: components.save + EDIT on Pie only (NOT Bar)
        // - fullEditor: components.save + EDIT on both Pie and Bar
        // - viewer: member-only (sees domain-wide or explicitly granted components)
        // - secretAuthor: creates private projection & panel referencing Bar (hidden from fullEditor)
        String authorRole = createRole(DOMAIN_A, "role-author");
        String partialRole = createRole(DOMAIN_A, "role-partial");
        String fullRole = createRole(DOMAIN_A, "role-full");
        String viewerRole = createRole(DOMAIN_A, "role-viewer");
        String secretRole = createRole(DOMAIN_A, "role-secret");

        String saveMgmtPolicy = createPolicy(DOMAIN_A, "pol-mgmt-save", PolicyTypes.MANAGEMENT);
        authStore.grantManagementOperation(DOMAIN_A, saveMgmtPolicy, ObjectSave.COMPONENT);
        authStore.grantManagementOperation(DOMAIN_A, saveMgmtPolicy, ObjectSave.PROJECTION);
        authStore.grantManagementOperation(DOMAIN_A, saveMgmtPolicy, ObjectSave.PANEL);
        String policyAdminMgmt = createPolicy(DOMAIN_A, "pol-mgmt-policy", PolicyTypes.MANAGEMENT);
        authStore.grantManagementOperation(DOMAIN_A, policyAdminMgmt, AuthorizationPolicies.CHANGE);

        String viewerObjPolicy = createPolicy(DOMAIN_A, "pol-obj-viewer", PolicyTypes.OBJECT);
        String partialObjPolicy = createPolicy(DOMAIN_A, "pol-obj-partial", PolicyTypes.OBJECT);
        String fullObjPolicy = createPolicy(DOMAIN_A, "pol-obj-full", PolicyTypes.OBJECT);

        bindRolePolicy(authorRole, saveMgmtPolicy, PolicyTypes.MANAGEMENT);
        bindRolePolicy(authorRole, policyAdminMgmt, PolicyTypes.MANAGEMENT);
        bindRolePolicy(partialRole, saveMgmtPolicy, PolicyTypes.MANAGEMENT);
        bindRolePolicy(partialRole, partialObjPolicy, PolicyTypes.OBJECT);
        bindRolePolicy(fullRole, saveMgmtPolicy, PolicyTypes.MANAGEMENT);
        bindRolePolicy(fullRole, fullObjPolicy, PolicyTypes.OBJECT);
        bindRolePolicy(viewerRole, viewerObjPolicy, PolicyTypes.OBJECT);
        bindRolePolicy(secretRole, saveMgmtPolicy, PolicyTypes.MANAGEMENT);

        String domainAMemberRole = domainMemberPolicy.require(DOMAIN_A).roleId();
        var author = subject(DOMAIN_A, "author", Set.of(authorRole, domainAMemberRole));
        var partialEditor = subject(DOMAIN_A, "partial", Set.of(partialRole, domainAMemberRole));
        var fullEditor = subject(DOMAIN_A, "full", Set.of(fullRole, domainAMemberRole));
        var viewer = subject(DOMAIN_A, "viewer", Set.of(viewerRole, domainAMemberRole));
        var secretAuthor = subject(DOMAIN_A, "secret", Set.of(secretRole, domainAMemberRole));

        // 1. First install via prepare + save with publicationAccess = { kind: "policy", policyId: viewerObjPolicy }
        assertNull(packageService.prepare(new PrepareInput(DOMAIN_A, "@acme/charts", "install",
                new PublicationAccess("policy", viewerObjPolicy)), author).current());

        var v1Release = releaseJson("@acme/charts", "1.0.0", DIGEST_V1,
                Map.of("@acme/charts/pie", "dist/pie.js", "@acme/charts/bar", "dist/bar.js"),
                List.of("dist/common.css"),
                List.of(
                        componentJson("@acme/charts:Pie", "@acme/charts/pie", "Pie", "Pie chart", "Geo"),
                        componentJson("@acme/charts:Bar", "@acme/charts/bar", "Bar", "Bar chart", null)));
        var v1Files = Map.of(
                "dist/pie.js", "export const Pie = 1;".getBytes(StandardCharsets.UTF_8),
                "dist/bar.js", "export const Bar = 1;".getBytes(StandardCharsets.UTF_8),
                "dist/common.css", ".chart{color:red}".getBytes(StandardCharsets.UTF_8),
                "package.json", "{\"name\":\"@acme/charts\"}".getBytes(StandardCharsets.UTF_8));
        String pieId = "domain-package:@acme/charts:Pie";
        String barId = "domain-package:@acme/charts:Bar";
        var v1MemberFiles = Map.of(
                pieId, List.of("dist/pie.js", "dist/common.css"),
                barId, List.of("dist/bar.js", "dist/common.css"));

        var summaryV1 = packageService.save(
                new SaveMetadata(DOMAIN_A, null, v1Release, v1MemberFiles,
                        new PublicationAccess("policy", viewerObjPolicy)),
                v1Files, author);
        assertEquals("@acme/charts", summaryV1.name());
        assertEquals("1.0.0", summaryV1.version());
        assertEquals(DIGEST_V1, summaryV1.digest());
        assertEquals(List.of(pieId, barId), summaryV1.componentIds());

        // Verify governed_product_object holds pointer-only definitions (no duplicated meaning/group/ports/files)
        var pieRow = productStore.find(new Key(DOMAIN_A, Kind.COMPONENT, pieId), true, false);
        assertNotNull(pieRow);
        assertEquals("author", pieRow.ownerId());
        assertEquals("domain-package", pieRow.definition().get("delivery").asText());
        assertEquals("@acme/charts", pieRow.definition().get("packageName").asText());
        assertEquals("@acme/charts:Pie", pieRow.definition().get("declarationId").asText());
        assertEquals(DIGEST_V1, pieRow.definition().get("digest").asText());
        assertFalse(pieRow.definition().has("meaning"));
        assertFalse(pieRow.definition().has("group"));
        assertFalse(pieRow.definition().has("files"));

        // Verify single-write, batch-write, and single-delete are ALL blocked on package members
        var singleUpsert = assertThrows(GovernedProductStorageService.Conflict.class, () -> productStorage.upsert(
                new UpsertInput(DOMAIN_A, Kind.COMPONENT, pieId, "author", "Pie", "ACTIVE", 1,
                        json.createObjectNode(), List.of(), null, true), author));
        assertEquals("COMPONENT_PACKAGE_MANAGED", singleUpsert.code);

        var batchUpsert = assertThrows(GovernedProductStorageService.Conflict.class, () -> productStorage.batchUpsert(
                new BatchInput(DOMAIN_A, List.of(
                        new UpsertInput(DOMAIN_A, Kind.PANEL, "panel-rollback-check", "author", "P", "ACTIVE", 0,
                                json.createObjectNode(), List.of(), null, true),
                        new UpsertInput(DOMAIN_A, Kind.COMPONENT, pieId, "author", "Pie", "ACTIVE", 1,
                                json.createObjectNode(), List.of(), null, true)), true), author));
        assertEquals("COMPONENT_PACKAGE_MANAGED", batchUpsert.code);
        assertNull(productStore.find(new Key(DOMAIN_A, Kind.PANEL, "panel-rollback-check"), false, false));

        var singleDelete = assertThrows(GovernedProductStorageService.Conflict.class, () -> productStorage.delete(
                new ProductStorageTypes.DeleteInput(DOMAIN_A, Kind.COMPONENT, pieId, 1, false, null, null, null, true),
                author));
        assertEquals("COMPONENT_PACKAGE_MANAGED", singleDelete.code);

        // 2. Runtime resolve & asset checks: viewer received USE on both via firstPublication policy
        var resolvedForViewer = packageService.resolve(new ResolveInput(DOMAIN_A, List.of(pieId)), viewer);
        assertEquals(1, resolvedForViewer.packages().size());
        assertEquals(List.of("@acme/charts:Pie"),
                resolvedForViewer.packages().getFirst().components().stream().map(c -> c.get("componentId").asText()).toList());
        assertEquals(Map.of("@acme/charts/pie", "dist/pie.js"), resolvedForViewer.packages().getFirst().entries());
        assertEquals(List.of("dist/common.css"), resolvedForViewer.packages().getFirst().styles());

        var pieAsset = packageService.asset(new AssetInput(DOMAIN_A, pieId, DIGEST_V1, "dist/pie.js"), viewer);
        assertEquals("export const Pie = 1;", new String(pieAsset.bytes(), StandardCharsets.UTF_8));
        // Asset denies sibling file (dist/bar.js) and package.json via Pie's componentId
        assertEquals("COMPONENT_UNAVAILABLE", assertThrows(Failure.class,
                () -> packageService.asset(new AssetInput(DOMAIN_A, pieId, DIGEST_V1, "dist/bar.js"), viewer)).code);
        assertEquals("COMPONENT_UNAVAILABLE", assertThrows(Failure.class,
                () -> packageService.asset(new AssetInput(DOMAIN_A, pieId, DIGEST_V1, "package.json"), viewer)).code);
        // Stale digest returns 409 REVISION_CONFLICT
        assertEquals("REVISION_CONFLICT", assertThrows(Failure.class,
                () -> packageService.asset(new AssetInput(DOMAIN_A, pieId, DIGEST_V2, "dist/pie.js"), viewer)).code);

        // 3. Partial EDIT refusal vs full EDIT admission
        // Grant partialEditor EDIT on Pie only; fullEditor EDIT on both Pie and Bar.
        authStore.grantObject(new ObjectGrant(partialObjPolicy,
                new ObjectTarget(DOMAIN_A, AuthorizationTypes.Kind.COMPONENT, pieId), Verb.EDIT, null));
        authStore.grantObject(new ObjectGrant(fullObjPolicy,
                new ObjectTarget(DOMAIN_A, AuthorizationTypes.Kind.COMPONENT, pieId), Verb.EDIT, null));
        authStore.grantObject(new ObjectGrant(fullObjPolicy,
                new ObjectTarget(DOMAIN_A, AuthorizationTypes.Kind.COMPONENT, barId), Verb.EDIT, null));

        assertEquals(HttpStatus.FORBIDDEN, assertThrows(Failure.class,
                () -> packageService.prepare(new PrepareInput(DOMAIN_A, "@acme/charts", "install", null), partialEditor)).status);
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(Failure.class,
                () -> packageService.prepare(new PrepareInput(DOMAIN_A, "@acme/charts", "delete", null), partialEditor)).status);
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(Failure.class,
                () -> packageService.save(new SaveMetadata(DOMAIN_A, DIGEST_V1, v1Release, v1MemberFiles, null),
                        v1Files, partialEditor)).status);
        assertEquals(HttpStatus.FORBIDDEN, assertThrows(Failure.class,
                () -> packageService.delete(new DomainComponentPackageService.DeleteInput(DOMAIN_A, "@acme/charts", DIGEST_V1),
                        partialEditor)).status);

        // fullEditor succeeds on prepare
        assertEquals(DIGEST_V1, packageService.prepare(
                new PrepareInput(DOMAIN_A, "@acme/charts", "install", null), fullEditor).current().get("digest").asText());

        // 4. Hidden reference protection (projection + direct panel slot) blocks removal & delete without leaking identities
        // secretAuthor creates a private projection referencing Bar AND a private panel directly slotting Bar
        productStorage.upsert(new UpsertInput(DOMAIN_A, Kind.PROJECTION, "secret-proj", "secret", "Secret Proj", "ACTIVE", 0,
                json.readTree("{\"componentId\":\"" + barId + "\"}"),
                List.of(new Reference(TargetKind.COMPONENT, barId, "projection.component")), null, true), secretAuthor);
        productStorage.upsert(new UpsertInput(DOMAIN_A, Kind.PANEL, "secret-panel", "secret", "Secret Panel", "ACTIVE", 0,
                json.readTree("{\"manifest\":{\"components\":{\"bar\":\"" + barId + "\"}}}"),
                List.of(new Reference(TargetKind.COMPONENT, barId, "member.component")), null, true), secretAuthor);

        // Storage list with targetFilter (usage = member.component) and includeReferences = true returns the panel edge.
        var directSlotPanels = productStorage.list(new ListInput(DOMAIN_A, false, Kind.PANEL, null, null,
                new TargetFilter(TargetKind.COMPONENT, List.of(barId), "member.component"), false, true, null));
        assertEquals(1, directSlotPanels.total());
        assertEquals("secret-panel", directSlotPanels.items().getFirst().id());
        assertTrue(directSlotPanels.items().getFirst().references().contains(
                new Reference(TargetKind.COMPONENT, barId, "member.component")));

        // Overwrite removing Bar while adding Line must fail 409 OBJECT_IN_USE with hidden counts and ZERO visible leaks
        String lineId = "domain-package:@acme/charts:Line";
        var v2RemoveBar = releaseJson("@acme/charts", "2.0.0", DIGEST_V2,
                Map.of("@acme/charts/pie", "dist/pie.js", "@acme/charts/line", "dist/line.js"),
                List.of("dist/common.css"),
                List.of(
                        componentJson("@acme/charts:Pie", "@acme/charts/pie", "Pie", "Pie v2", "Geo"),
                        componentJson("@acme/charts:Line", "@acme/charts/line", "Line", "Line chart", "Geo")));
        var v2Files = Map.of(
                "dist/pie.js", "export const Pie = 2;".getBytes(StandardCharsets.UTF_8),
                "dist/line.js", "export const Line = 2;".getBytes(StandardCharsets.UTF_8),
                "dist/common.css", ".chart{color:blue}".getBytes(StandardCharsets.UTF_8));
        var v2MemberFiles = Map.of(
                pieId, List.of("dist/pie.js", "dist/common.css"),
                lineId, List.of("dist/line.js", "dist/common.css"));

        var blockedOverwrite = assertThrows(Failure.class, () -> packageService.save(
                new SaveMetadata(DOMAIN_A, DIGEST_V1, v2RemoveBar, v2MemberFiles, new PublicationAccess("domain", null)),
                v2Files, fullEditor));
        assertEquals(HttpStatus.CONFLICT, blockedOverwrite.status);
        assertEquals("OBJECT_IN_USE", blockedOverwrite.code);
        assertTrue(blockedOverwrite.usedBy.projections().isEmpty());
        assertTrue(blockedOverwrite.usedBy.panels().isEmpty());
        assertEquals(1, blockedOverwrite.usedBy.hiddenCounts().projections());
        assertEquals(1, blockedOverwrite.usedBy.hiddenCounts().panels());
        // Verify rollback left V1 completely intact
        assertEquals(DIGEST_V1, packageStore.findPackage(DOMAIN_A, "@acme/charts").digest());
        assertNull(packageStore.findMember(DOMAIN_A, lineId));

        // Uninstall also blocked by hidden references
        var blockedDelete = assertThrows(Failure.class, () -> packageService.delete(
                new DomainComponentPackageService.DeleteInput(DOMAIN_A, "@acme/charts", DIGEST_V1), fullEditor));
        assertEquals("OBJECT_IN_USE", blockedDelete.code);
        assertEquals(1, blockedDelete.usedBy.hiddenCounts().projections());
        assertEquals(1, blockedDelete.usedBy.hiddenCounts().panels());

        // Remove only the projection; direct panel slot reference STILL blocks removal of Bar!
        productStorage.delete(new ProductStorageTypes.DeleteInput(DOMAIN_A, Kind.PROJECTION, "secret-proj", 1,
                false, null, null, null, true), secretAuthor);
        var blockedByDirectSlot = assertThrows(Failure.class, () -> packageService.save(
                new SaveMetadata(DOMAIN_A, DIGEST_V1, v2RemoveBar, v2MemberFiles, new PublicationAccess("domain", null)),
                v2Files, fullEditor));
        assertEquals("OBJECT_IN_USE", blockedByDirectSlot.code);
        assertEquals(0, blockedByDirectSlot.usedBy.hiddenCounts().projections());
        assertEquals(1, blockedByDirectSlot.usedBy.hiddenCounts().panels());

        // Remove the direct panel slot reference -> overwrite now succeeds atomically!
        productStorage.delete(new ProductStorageTypes.DeleteInput(DOMAIN_A, Kind.PANEL, "secret-panel", 1,
                false, null, null, null, true), secretAuthor);
        var summaryV2 = packageService.save(
                new SaveMetadata(DOMAIN_A, DIGEST_V1, v2RemoveBar, v2MemberFiles, new PublicationAccess("domain", null)),
                v2Files, fullEditor);
        assertEquals(DIGEST_V2, summaryV2.digest());
        assertEquals(List.of(pieId, lineId), summaryV2.componentIds());

        // Retained Pie preserved original owner ("author") & revision bumped to 2; removed Bar & its grants retired;
        // newly added Line owned by "full" and opened domain-wide via publicationAccess = domain!
        var retainedPie = productStore.find(new Key(DOMAIN_A, Kind.COMPONENT, pieId), true, false);
        assertEquals("author", retainedPie.ownerId());
        assertEquals(2, retainedPie.revision());
        assertEquals(DIGEST_V2, retainedPie.definition().get("digest").asText());
        assertNull(productStore.find(new Key(DOMAIN_A, Kind.COMPONENT, barId), false, false));
        assertTrue(authStore.objectGrants(
                new ObjectTarget(DOMAIN_A, AuthorizationTypes.Kind.COMPONENT, barId), Verb.EDIT, Set.of(fullObjPolicy)).isEmpty());

        var addedLine = productStore.find(new Key(DOMAIN_A, Kind.COMPONENT, lineId), true, false);
        assertEquals("full", addedLine.ownerId());
        assertEquals(1, addedLine.revision());
        // Viewer can resolve Line (opened domain-wide), while partialEditor still has no EDIT on Line
        var viewerLine = packageService.resolve(new ResolveInput(DOMAIN_A, List.of(lineId)), viewer);
        assertEquals(1, viewerLine.packages().size());
        // Updated file bytes served for V2 digest
        assertEquals("export const Pie = 2;",
                new String(packageService.asset(new AssetInput(DOMAIN_A, pieId, DIGEST_V2, "dist/pie.js"), viewer).bytes(),
                        StandardCharsets.UTF_8));

        // 4b. Full uninstall removes artifact, files, members, governed objects, and grants atomically
        String geoId = "domain-package:geo:Map";
        var geoRelease = releaseJson("geo", "1.0.0", DIGEST_V1,
                Map.of("geo", "dist/map.js"), null,
                List.of(componentJson("geo:Map", "geo", "Map", "Geo map", "地理")));
        packageService.save(
                new SaveMetadata(DOMAIN_A, null, geoRelease, Map.of(geoId, List.of("dist/map.js")),
                        new PublicationAccess("domain", null)),
                Map.of("dist/map.js", "export const Map = 1;".getBytes(StandardCharsets.UTF_8)),
                author);
        // Stale digest refused on delete
        assertEquals("REVISION_CONFLICT", assertThrows(Failure.class, () -> packageService.delete(
                new DomainComponentPackageService.DeleteInput(DOMAIN_A, "geo", DIGEST_V2), author)).code);
        // Matching digest deletes cleanly
        packageService.delete(new DomainComponentPackageService.DeleteInput(DOMAIN_A, "geo", DIGEST_V1), author);
        assertNull(packageStore.findPackage(DOMAIN_A, "geo"));
        assertNull(packageStore.findMember(DOMAIN_A, geoId));
        assertNull(productStore.find(new Key(DOMAIN_A, Kind.COMPONENT, geoId), false, false));
        assertEquals(0, count("SELECT count(*) FROM domain_component_package_file WHERE domain_id = ? AND package_name = 'geo'", DOMAIN_A));
        assertTrue(authStore.objectGrants(
                new ObjectTarget(DOMAIN_A, AuthorizationTypes.Kind.COMPONENT, geoId), Verb.USE,
                Set.of(domainMemberPolicy.require(DOMAIN_A).policyId())).isEmpty());
        assertEquals("COMPONENT_PACKAGE_NOT_FOUND", assertThrows(Failure.class, () -> packageService.delete(
                new DomainComponentPackageService.DeleteInput(DOMAIN_A, "geo", DIGEST_V1), author)).code);

        // 5. Cross-domain isolation & domain deletion cleanup
        String domainBRole = createRole(DOMAIN_B, "role-b");
        String domainBMgmt = createPolicy(DOMAIN_B, "pol-b-save", PolicyTypes.MANAGEMENT);
        authStore.grantManagementOperation(DOMAIN_B, domainBMgmt, ObjectSave.COMPONENT);
        bindRolePolicy(domainBRole, domainBMgmt, PolicyTypes.MANAGEMENT);
        String domainBMemberRole = domainMemberPolicy.require(DOMAIN_B).roleId();
        var userB = subject(DOMAIN_B, "user-b", Set.of(domainBRole, domainBMemberRole));

        // Install same package name in Domain B with V3 digest
        var v3DomainB = releaseJson("@acme/charts", "3.0.0", DIGEST_V3,
                Map.of("@acme/charts/pie", "dist/pie.js"), null,
                List.of(componentJson("@acme/charts:Pie", "@acme/charts/pie", "Pie", "Domain B Pie", null)));
        packageService.save(
                new SaveMetadata(DOMAIN_B, null, v3DomainB, Map.of(pieId, List.of("dist/pie.js")), null),
                Map.of("dist/pie.js", "export const Pie = 'B';".getBytes(StandardCharsets.UTF_8)),
                userB);
        assertEquals("export const Pie = 'B';",
                new String(packageService.asset(new AssetInput(DOMAIN_B, pieId, DIGEST_V3, "dist/pie.js"), userB).bytes(),
                        StandardCharsets.UTF_8));
        // Domain B cannot see Domain A's Line component
        assertEquals("COMPONENT_UNAVAILABLE", assertThrows(Failure.class,
                () -> packageService.resolve(new ResolveInput(DOMAIN_B, List.of(lineId)), userB)).code);

        // Delete Domain A atomically via JdbcDomainDataCleaner -> Domain A package, files, members, objects, grants all cleared;
        // Domain B's same-named package remains completely untouched!
        var cleaner = new JdbcDomainDataCleaner(jdbc, transactions, platformEvents, cleanupRecovery, null);
        cleaner.deleteDomainAtomically(DOMAIN_A, "Domain A", "superAdmin", "superAdmin");

        assertEquals(0, count("SELECT count(*) FROM domain_component_package WHERE domain_id = ?", DOMAIN_A));
        assertEquals(0, count("SELECT count(*) FROM domain_component_package_file WHERE domain_id = ?", DOMAIN_A));
        assertEquals(0, count("SELECT count(*) FROM domain_component_package_member WHERE domain_id = ?", DOMAIN_A));
        assertEquals(0, count("SELECT count(*) FROM governed_product_object WHERE domain_id = ?", DOMAIN_A));
        assertEquals(0, count("SELECT count(*) FROM object_policy_grant WHERE domain_id = ?", DOMAIN_A));

        assertEquals(1, count("SELECT count(*) FROM domain_component_package WHERE domain_id = ?", DOMAIN_B));
        assertEquals(1, count("SELECT count(*) FROM domain_component_package_file WHERE domain_id = ?", DOMAIN_B));
        assertEquals(1, count("SELECT count(*) FROM domain_component_package_member WHERE domain_id = ?", DOMAIN_B));
        assertEquals("export const Pie = 'B';",
                new String(packageService.asset(new AssetInput(DOMAIN_B, pieId, DIGEST_V3, "dist/pie.js"), userB).bytes(),
                        StandardCharsets.UTF_8));
    }

    private SubjectContext subject(String domainId, String userId, Set<String> roles) {
        when(subjects.resolveRoles(domainId, userId)).thenReturn(
                new RoleResolution(roles, Set.of(), List.of(), Set.of(), Map.of(), false));
        return authorization.resolveSubject(new VerifiedIdentity(domainId, userId, CredentialLimit.UNRESTRICTED));
    }

    private String createRole(String domainId, String id) {
        jdbc.update("INSERT INTO sys_role(id, role_name, role_type, domain_id) VALUES (?, ?, 1, ?)", id, id, domainId);
        return id;
    }

    private String createPolicy(String domainId, String id, int postType) {
        jdbc.update("INSERT INTO sys_post(id, post_name, post_type, domain_id) VALUES (?, ?, ?, ?)", id, id, postType, domainId);
        return id;
    }

    private void bindRolePolicy(String roleId, String policyId, int postType) {
        jdbc.update("INSERT INTO sys_role_post_rlt(id, role_id, post_id, post_type) VALUES (?, ?, ?, ?)",
                roleId + ":" + policyId, roleId, policyId, postType);
    }

    private JsonNode releaseJson(String name, String version, String digest, Map<String, String> entries,
            List<String> styles, List<Map<String, Object>> components) {
        var map = new LinkedHashMap<String, Object>();
        map.put("name", name);
        map.put("version", version);
        map.put("author", "Test Team");
        map.put("digest", digest);
        map.put("entries", entries);
        if (styles != null) map.put("styles", styles);
        map.put("components", components);
        return json.valueToTree(map);
    }

    private static Map<String, Object> componentJson(String id, String module, String exportName, String meaning, String group) {
        var map = new LinkedHashMap<String, Object>();
        map.put("componentId", id);
        map.put("module", module);
        map.put("exportName", exportName);
        map.put("meaning", meaning);
        if (group != null) map.put("group", group);
        return map;
    }

    private int count(String sql, Object... args) {
        Integer value = jdbc.queryForObject(sql, Integer.class, args);
        return value == null ? 0 : value;
    }
}
