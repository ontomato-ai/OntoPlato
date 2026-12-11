package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSON;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationEntryEvents;
import io.ontomato.dataengine.applications.ApplicationPanelUse;
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import java.nio.charset.StandardCharsets;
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
    void administratorCreateKindsCoverEveryCreatableKindExactly() {
        var expected = EnumSet.noneOf(Kind.class);
        for (Kind kind : Kind.values()) {
            try {
                AuthorizationPolicies.requireCreateDecision(kind);
                expected.add(kind);
            } catch (RuntimeException ignored) {
                // Non-creatable kinds such as ENTRY and SKILL are excluded.
            }
        }
        assertEquals(expected, DomainDefaultObjectGrants.administratorCreateKinds());
        assertEquals(Set.of(Kind.AGENT, Kind.METRIC, Kind.TRIGGER), DomainDefaultObjectGrants.memberCreateKinds());
        assertTrue(DomainDefaultObjectGrants.administratorCreateKinds()
                .containsAll(DomainDefaultObjectGrants.memberCreateKinds()));
    }

    @Test
    void memberEntriesIncludeAgentCreationSettingsAndAreDisjointFromRoleEntries() throws Exception {
        assertTrue(DomainDefaultObjectGrants.memberEntries().containsAll(Set.of(
                "home/home",
                "agents/agents",
                "agents/agents-agent-settings",
                "dashboards/dashboards-main",
                "schedules/schedules-tasks")));
        assertTrue(DomainDefaultObjectGrants.userEntries().stream()
                .noneMatch(DomainDefaultObjectGrants.memberEntries()::contains));
        assertTrue(DomainDefaultObjectGrants.administratorRoleEntries().stream()
                .noneMatch(DomainDefaultObjectGrants.memberEntries()::contains));
        var union = new LinkedHashSet<>(DomainDefaultObjectGrants.memberEntries());
        union.addAll(DomainDefaultObjectGrants.administratorRoleEntries());
        assertEquals(DomainDefaultObjectGrants.allBuiltinEntries(), union);
        var javaDetailEntries = javaBuiltinDetailEntries();
        assertTrue(javaDetailEntries.contains("browser/browser-object-detail"));
        assertTrue(javaDetailEntries.contains("permissions/permissions-member-detail"));
        assertTrue(javaDetailEntries.contains("ontology/ontology-relation-detail"));
        assertTrue(javaDetailEntries.contains("ontology/ontology-member-detail"));
        assertTrue(DomainDefaultObjectGrants.allBuiltinEntries().stream().noneMatch(javaDetailEntries::contains));
        assertTrue(DomainDefaultObjectGrants.allBuiltinEntries().contains("operations/ops-turn-evidence"));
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
        assertEquals(
                DomainDefaultObjectGrants.administratorCreateKinds().stream().map(Enum::name).collect(Collectors.toCollection(TreeSet::new)),
                readStrings(tree.get("administratorCreateKinds")));
        assertEquals(
                DomainDefaultObjectGrants.memberCreateKinds().stream().map(Enum::name).collect(Collectors.toCollection(TreeSet::new)),
                readStrings(tree.get("memberCreateKinds")));
        var mappedEntries = new TreeSet<String>();
        tree.get("rules").forEach(rule -> {
            var target = rule.get("target");
            if (target != null && "ENTRY".equals(target.path("kind").asText())) {
                mappedEntries.add(target.path("key").asText());
            }
        });
        assertTrue(mappedEntries.stream().noneMatch(javaBuiltinDetailEntries()::contains));
        assertTrue(mappedEntries.contains("operations/ops-turn-evidence"));
    }

    @Test
    void newDomainAndLegacyUpgradeEmitIdenticalDomainMemberDefaultsAndCompleteAdminCreates() {
        var members = mock(DomainMemberPolicy.class);
        when(members.require("d")).thenReturn(new PolicyRef("member-role", "member-policy", PolicyKind.OBJECT));
        var newDomainStore = mock(JdbcAuthorizationStore.class);
        var posts = mock(PostSvc.class);
        when(posts.createPresetPolicy(any(SysPost.class))).thenReturn("user-policy", "admin-policy");
        var links = mock(SysRolePostRltDao.class);
        var policies = new ApplicationEntryPolicies(members, newDomainStore, posts, links);

        policies.initializeDomain("d", "user-role", "admin-role");

        var newDomainCaptor = ArgumentCaptor.forClass(ObjectGrant.class);
        verify(newDomainStore, atLeastOnce()).grantObject(newDomainCaptor.capture());
        var allNewDomainGrants = Set.copyOf(newDomainCaptor.getAllValues());

        var newDomainMemberGrants = allNewDomainGrants.stream()
                .filter(g -> "member-policy".equals(g.policyId()))
                .collect(Collectors.toSet());
        var newDomainUserCreateGrants = allNewDomainGrants.stream()
                .filter(g -> "user-policy".equals(g.policyId()) && g.verb() == Verb.CREATE)
                .collect(Collectors.toSet());
        var newDomainAdminCreateKinds = allNewDomainGrants.stream()
                .filter(g -> "admin-policy".equals(g.policyId()) && g.verb() == Verb.CREATE)
                .map(g -> g.target().kind())
                .collect(Collectors.toSet());

        assertTrue(newDomainUserCreateGrants.isEmpty(), "Default user role template must not duplicate CREATE grants");
        assertEquals(DomainDefaultObjectGrants.administratorCreateKinds(), newDomainAdminCreateKinds);

        // Compare against upgrade member default initialization path.
        var upgradeStore = mock(JdbcAuthorizationStore.class);
        var upgradePolicies = new ApplicationEntryPolicies(members, upgradeStore, null, null);
        upgradePolicies.initializeDomainMemberDefaults("d");

        var upgradeCaptor = ArgumentCaptor.forClass(ObjectGrant.class);
        verify(upgradeStore, atLeastOnce()).grantObject(upgradeCaptor.capture());
        assertEquals(newDomainMemberGrants, Set.copyOf(upgradeCaptor.getAllValues()));

        // Compare against upgrade prepare-trigger-create path.
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForList("SELECT id FROM sys_domain ORDER BY id", String.class)).thenReturn(List.of("d"));
        var prepareStore = mock(JdbcAuthorizationStore.class);
        when(prepareStore.domainPolicy("d")).thenReturn(new PolicyRef("member-role", "member-policy", PolicyKind.OBJECT));
        var transactions = mock(TransactionTemplate.class);
        doAnswer(call -> {
            call.<java.util.function.Consumer<TransactionStatus>>getArgument(0).accept(mock(TransactionStatus.class));
            return null;
        }).when(transactions).executeWithoutResult(any());

        LegacyAuthorizationUpgrade.prepareTriggerCreate(jdbc, transactions, prepareStore);

        var prepareCaptor = ArgumentCaptor.forClass(ObjectGrant.class);
        verify(prepareStore, atLeastOnce()).grantObject(prepareCaptor.capture());
        var newDomainMemberCreateGrants = newDomainMemberGrants.stream()
                .filter(g -> g.verb() == Verb.CREATE)
                .collect(Collectors.toSet());
        assertEquals(newDomainMemberCreateGrants, Set.copyOf(prepareCaptor.getAllValues()));
    }

    @Test
    void grantRoleDefaultsSucceedsWithSuffixedPresetPolicyWhenSameNameObjectPolicyExists() {
        var stored = new ArrayList<SysPost>();
        var existing = new SysPost();
        existing.setId("manual-obj-policy");
        existing.setDomainId("d");
        existing.setPostName("Application entries (Analyst)");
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
            inserted.setId("preset-policy-2");
            stored.add(inserted);
            return inserted.getId();
        });

        var members = mock(DomainMemberPolicy.class);
        var store = mock(JdbcAuthorizationStore.class);
        var links = mock(SysRolePostRltDao.class);
        var postSvc = new PostSvcImpl(postDao, null, links, members);
        var entries = new ApplicationEntryPolicies(members, store, postSvc, links);

        entries.grantRoleDefaults("d", "role-analyst", "Analyst", Set.of("browser/browser-data"), Set.of());

        assertEquals(2, stored.size());
        assertEquals("Application entries (Analyst) 2", stored.get(1).getPostName());
        assertEquals(PolicyTypes.OBJECT, stored.get(1).getPostType());
        var linkCaptor = ArgumentCaptor.forClass(SysRolePostRlt.class);
        verify(links).insert(linkCaptor.capture());
        assertEquals("role-analyst", linkCaptor.getValue().getRoleId());
        assertEquals("preset-policy-2", linkCaptor.getValue().getPostId());
        verify(store).grantObject(new ObjectGrant("preset-policy-2",
                new ObjectTarget("d", Kind.ENTRY, "browser/browser-data"), Verb.ENTER, null));
    }

    private static Set<String> javaBuiltinDetailEntries() throws Exception {
        var result = new TreeSet<String>();
        var resolver = new PathMatchingResourcePatternResolver();
        for (var resource : resolver.getResources("classpath*:applications/*.json")) {
            var raw = JSON.parseObject(resource.getContentAsString(StandardCharsets.UTF_8));
            var appId = raw.getString("id");
            var declaration = raw.getJSONObject("declaration");
            var uses = declaration == null ? null : declaration.getList("panelUses", ApplicationPanelUse.class);
            if (uses == null) continue;
            for (var use : uses) {
                if (use != null && use.isDetailEntry()) {
                    result.add(ApplicationEntryEvents.entryId(appId, use.id()));
                }
            }
        }
        for (var resource : resolver.getResources("classpath*:application-permissions/*.json")) {
            var filename = resource.getFilename();
            if (filename == null || !filename.endsWith(".json")) continue;
            var appId = filename.substring(0, filename.length() - ".json".length());
            var raw = JSON.parseObject(resource.getContentAsString(StandardCharsets.UTF_8));
            var uses = raw == null ? null : raw.getList("panelUses", ApplicationPanelUse.class);
            if (uses == null) continue;
            for (var use : uses) {
                if (use != null && use.isDetailEntry()) {
                    result.add(ApplicationEntryEvents.entryId(appId, use.id()));
                }
            }
        }
        return result;
    }

    private static Set<String> readStrings(com.fasterxml.jackson.databind.JsonNode array) {
        assertNotNull(array);
        assertTrue(array.isArray());
        var result = new TreeSet<String>();
        array.forEach(node -> result.add(node.asText()));
        return result;
    }
}
