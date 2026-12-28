package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationEntryEvents;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.episteme.EpistemeGovernance;
import io.ontomato.dataengine.productstorage.BuiltinProductCatalog;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageStore;
import io.ontomato.dataengine.productstorage.ProductStorageTypes;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.EnumSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Objects;
import java.util.Set;
import java.util.TreeSet;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.ArgumentCaptor;
import org.springframework.core.io.support.PathMatchingResourcePatternResolver;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class DomainDefaultObjectGrantsTest {
    @Test
    void theMemberSaveDefaultsNameThreeIndividualOperations() {
        assertEquals(Set.of(ObjectSave.AGENT, ObjectSave.METRIC, ObjectSave.TRIGGER),
                DomainMemberPolicy.DEFAULT_MANAGEMENT_OPERATIONS);
    }

    @Test
    void memberEntriesIncludeAgentCreationSettingsAndAreDisjointFromRoleEntries() {
        assertTrue(DomainDefaultObjectGrants.memberEntries().containsAll(Set.of(
                "home/home",
                "home/home-object-detail-body",
                "home/home-share-links",
                "agents/agents",
                "agents/agents-agent-settings",
                "agents/agents-agent-detail",
                "dashboards/dashboards-main",
                "schedules/schedules-tasks",
                "taxis/taxis")));
        assertTrue(DomainDefaultObjectGrants.userEntries().stream()
                .noneMatch(DomainDefaultObjectGrants.memberEntries()::contains));
        assertTrue(DomainDefaultObjectGrants.administratorRoleEntries().stream()
                .noneMatch(DomainDefaultObjectGrants.memberEntries()::contains));
        var union = new LinkedHashSet<>(DomainDefaultObjectGrants.memberEntries());
        union.addAll(DomainDefaultObjectGrants.administratorRoleEntries());
        assertEquals(DomainDefaultObjectGrants.allBuiltinEntries(), union);
    }

    @Test
    void everyNonEpistemeShippedBuiltinEntryHasDefaultGrantRuleIncludingRailDefaultsAndSandboxEgress() throws Exception {
        var mapper = new ObjectMapper();
        var registry = new ApplicationRegistry();
        var declared = new TreeSet<String>();
        for (var resource : new PathMatchingResourcePatternResolver().getResources("classpath*:applications/*.json")) {
            var root = mapper.readTree(resource.getInputStream());
            String appId = root.required("id").asText();
            var rawDeclaration = mapper.treeToValue(root.required("declaration"), ApplicationCatalog.Declaration.class);
            var extended = registry.extendBuiltinDeclaration(appId, rawDeclaration);
            if (!extended.panelUses().isEmpty()) {
                for (var use : extended.panelUses()) {
                    declared.add(ApplicationEntryEvents.entryId(appId, use.id()));
                }
            } else {
                String entryKey = root.path("entry").path("entryKey").asText("main");
                declared.add(ApplicationEntryEvents.entryId(appId, entryKey));
            }
        }
        declared.remove(EpistemeGovernance.OPERATOR_ENTRY_ID);

        assertEquals(declared, new TreeSet<>(DomainDefaultObjectGrants.allBuiltinEntries()));
        assertTrue(DomainDefaultObjectGrants.administratorRoleEntries().contains("settings/rail-defaults"));
        assertTrue(DomainDefaultObjectGrants.administratorRoleEntries().contains("settings/sandbox-egress"));
        assertFalse(DomainDefaultObjectGrants.memberEntries().contains("settings/rail-defaults"));
        assertFalse(DomainDefaultObjectGrants.memberEntries().contains("settings/sandbox-egress"));
    }

    @Test
    void upgradeContractMatchesSingleSourceOfTruth(@TempDir Path dir) throws Exception {
        Path contractFile = dir.resolve("permission-contract.json");
        var mapper = new ObjectMapper();
        LegacyAuthorizationUpgrade.writeContract(mapper, contractFile);

        var tree = mapper.readTree(contractFile.toFile());
        assertEquals(new TreeSet<>(DomainDefaultObjectGrants.allBuiltinEntries()), readStrings(tree.get("administratorEntries")));
        assertEquals(new TreeSet<>(DomainDefaultObjectGrants.memberEntries()), readStrings(tree.get("memberEntries")));
        assertNull(tree.get("detailEntries"));
        assertEquals(new TreeSet<>(DomainMemberPolicy.DEFAULT_MANAGEMENT_OPERATIONS),
                readStrings(tree.get("memberManagementOperations")));
    }

    @Test
    void userManagementOperationsAlignWithUserEntryGroups() {
        assertEquals(Set.of(
                "ontology-model.read",
                "business-knowledge.read",
                "workflow.grants.read",
                "skills.library.read",
                "mcp.services.read",
                "mcp.published.read"), DomainDefaultObjectGrants.userManagementOperations());
        assertEquals(Set.of("ontology-model.read"),
                DomainDefaultObjectGrants.userManagementOperationsForEntries(Set.of("ontology/ontology-playground")));
        assertEquals(Set.of("business-knowledge.read", "skills.library.read"),
                DomainDefaultObjectGrants.userManagementOperationsForEntries(Set.of(
                        "ontology/business-knowledge", "ontology/ontology-skills")));
        assertEquals(Set.of(),
                DomainDefaultObjectGrants.userManagementOperationsForEntries(Set.of("browser/browser-data", "home/home")));
    }

    @Test
    void newDomainInitializesPresetAgentsBeforeGrantingEntryDependencies() {
        var members = mock(DomainMemberPolicy.class);
        when(members.require("d")).thenReturn(new PolicyRef("member-role", "member-policy", PolicyKind.OBJECT));
        when(members.requireManagement("d")).thenReturn(new PolicyRef("member-role", "management-policy", PolicyKind.MANAGEMENT));
        var store = mock(JdbcAuthorizationStore.class);
        var posts = mock(PostSvc.class);
        when(posts.createPresetPolicy(any(SysPost.class))).thenReturn("user-policy", "admin-policy", "admin-data-policy", "admin-mgmt-policy", "user-read-mgmt-policy");
        var deps = mock(io.ontomato.dataengine.productstorage.GovernedEntryDependencies.class);
        var presets = mock(io.ontomato.dataengine.productstorage.PresetAgentInitializer.class);
        var policies = new ApplicationEntryPolicies(members, store, posts, mock(SysRolePostRltDao.class), deps, presets);

        policies.initializeDomain("d", "user-role", "admin-role");

        var order = inOrder(presets, deps);
        order.verify(presets).initializeDomain("d");
        order.verify(deps).readRegistered("d", DomainDefaultObjectGrants.memberEntries());
        for (String operation : DomainMemberPolicy.DEFAULT_MANAGEMENT_OPERATIONS) {
            verify(store).grantManagementOperation("d", "management-policy", operation);
        }
        for (String operation : DomainDefaultObjectGrants.userManagementOperations()) {
            verify(store).grantManagementOperation("d", "user-read-mgmt-policy", operation);
        }
        verify(store).grantManagementOperation("d", "admin-mgmt-policy", AuthorizationWildcards.ALL);
        verify(store, never()).grantManagementOperation(eq("d"), eq("user-read-mgmt-policy"), eq(AuthorizationWildcards.ALL));
        verify(store, never()).grantManagementOperation(eq("d"), eq("management-policy"), eq(AuthorizationWildcards.ALL));
        verify(store, never()).grantObject(argThat(grant -> !grant.policyId().equals("admin-policy")
                && AuthorizationWildcards.isWildcardKey(grant.target().kind(), grant.target().id())));
        for (var spec : ObjectPermissionVocabulary.objectSpecs()) {
            var target = new ObjectTarget("d", spec.kind(), AuthorizationWildcards.ALL);
            verify(store).grantObject(new ObjectGrant("admin-policy", target, spec.highestAuthorVerb(), null));
            if (spec.action()) verify(store).grantObject(new ObjectGrant("admin-policy", target, Verb.EXECUTE,
                    io.ontomato.dataengine.bean.workflow.GrantScope.ALL));
        }
        verify(store).grantObject(new ObjectGrant("admin-policy", new ObjectTarget("d", Kind.ENTRY, AuthorizationWildcards.ALL),
                Verb.ENTER, null));
    }

    @Test
    void grantRoleDefaultsSucceedsWithSuffixedPresetPolicyWhenSameNameObjectPolicyExists() {
        var stored = new ArrayList<SysPost>();
        var existing = new SysPost();
        existing.setId("manual-obj-policy");
        existing.setDomainId("d");
        existing.setPostName("Application entries (User)");
        existing.setPostType(PolicyTypes.OBJECT);
        existing.setParentId("0");
        existing.setFullData(0);
        stored.add(existing);

        var postDao = mock(SysPostDao.class);
        when(postDao.queryList(any(CSysPost.class))).thenAnswer(call -> {
            CSysPost query = call.getArgument(0);
            return stored.stream()
                    .filter(row -> query.getDomainIdEqual() == null || query.getDomainIdEqual().equals(row.getDomainId()))
                    .filter(row -> query.getPostType() == null || Objects.equals(query.getPostType(), row.getPostType()))
                    .filter(row -> query.getPostNameEqual() == null || query.getPostNameEqual().equals(row.getPostName()))
                    .toList();
        });
        when(postDao.insert(any(SysPost.class))).thenAnswer(call -> {
            SysPost inserted = call.getArgument(0);
            inserted.setId("preset-policy-" + (stored.size() + 1));
            stored.add(inserted);
            return inserted.getId();
        });

        var members = mock(DomainMemberPolicy.class);
        when(members.require("d")).thenReturn(new PolicyRef("member", "member-policy", PolicyKind.OBJECT));
        when(members.requireManagement("d")).thenReturn(new PolicyRef("member", "management-policy", PolicyKind.MANAGEMENT));
        var store = mock(JdbcAuthorizationStore.class);
        var links = mock(SysRolePostRltDao.class);
        var postSvc = new PostSvcImpl(postDao, null, links, members);
        var entries = new ApplicationEntryPolicies(members, store, postSvc, links,
                mock(io.ontomato.dataengine.productstorage.GovernedEntryDependencies.class),
                mock(io.ontomato.dataengine.productstorage.PresetAgentInitializer.class));

        entries.initializeDomain("d", "role-analyst", "role-admin");

        var userObject = stored.stream().filter(policy -> "Application entries (User) 2".equals(policy.getPostName()))
                .findFirst().orElseThrow();
        var userManagement = stored.stream().filter(policy -> "Application read operations (User)".equals(policy.getPostName()))
                .findFirst().orElseThrow();
        var fullData = stored.stream().filter(policy -> PolicyTypes.isFullData(policy.getPostType(), policy.getFullData()))
                .findFirst().orElseThrow();
        verify(links).insert(argThat(link -> fullData.getId().equals(link.getPostId())
                && "role-admin".equals(link.getRoleId())));
        verify(links, never()).insert(argThat(link -> fullData.getId().equals(link.getPostId())
                && !"role-admin".equals(link.getRoleId())));
        verify(store).grantObject(new ObjectGrant(userObject.getId(),
                new ObjectTarget("d", Kind.ENTRY, "browser/browser-data"), Verb.ENTER, null));
        for (String operation : DomainDefaultObjectGrants.userManagementOperations()) {
            verify(store).grantManagementOperation("d", userManagement.getId(), operation);
        }

    }

    @Test
    void newDomainGrantsAllSdkAndRegisteredPlatformPackageComponentsToDomainMemberDefault() {
        var members = mock(DomainMemberPolicy.class);
        when(members.require("d")).thenReturn(new PolicyRef("member-role", "member-policy", PolicyKind.OBJECT));
        when(members.requireManagement("d")).thenReturn(new PolicyRef("member-role", "management-policy", PolicyKind.MANAGEMENT));
        var store = mock(JdbcAuthorizationStore.class);
        when(store.objectGrantsForVerbs(any(), any(), any())).thenReturn(List.of());
        var posts = mock(PostSvc.class);
        when(posts.createPresetPolicy(any(SysPost.class))).thenReturn("user-policy", "admin-policy", "admin-data-policy", "admin-mgmt-policy", "user-read-mgmt-policy");
        var deps = mock(io.ontomato.dataengine.productstorage.GovernedEntryDependencies.class);
        when(deps.readRegistered(anyString(), any())).thenReturn(List.of());
        var presets = mock(io.ontomato.dataengine.productstorage.PresetAgentInitializer.class);
        var builtins = new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(
                new BuiltinProductCatalog.Item(ProductStorageTypes.Kind.COMPONENT, "@ontomato/sdk:EChart", "EChart", null, List.of(), null),
                new BuiltinProductCatalog.Item(ProductStorageTypes.Kind.COMPONENT, "@ontomato/sdk:TwoPaneLayout", "TwoPaneLayout", null, List.of(), null),
                new BuiltinProductCatalog.Item(ProductStorageTypes.Kind.PANEL, "builtin-product-home", "Home", true, List.of(), null))));
        var platformPackages = mock(PlatformComponentPackageStore.class);
        when(platformPackages.listComponentIds()).thenReturn(List.of("chora:Card", "chora:Editor"));

        var policies = new ApplicationEntryPolicies(members, store, posts, mock(SysRolePostRltDao.class),
                deps, presets, null, null, builtins, platformPackages);
        policies.initializeDomain("d", "user-role", "admin-role");

        for (String componentId : List.of("@ontomato/sdk:EChart", "@ontomato/sdk:TwoPaneLayout", "chora:Card", "chora:Editor")) {
            verify(store).grantObject(new ObjectGrant("member-policy",
                    new ObjectTarget("d", Kind.COMPONENT, componentId), Verb.USE, null));
        }
    }

    private static Set<String> readStrings(com.fasterxml.jackson.databind.JsonNode array) {
        assertNotNull(array);
        assertTrue(array.isArray());
        var result = new TreeSet<String>();
        array.forEach(node -> result.add(node.asText()));
        return result;
    }
}
