package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.service.sys.PostSvc;
import java.nio.file.Path;
import java.util.EnumSet;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.ArgumentCaptor;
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
    void memberEntriesIncludeAgentCreationSettingsAndAreDisjointFromRoleEntries() {
        assertTrue(DomainDefaultObjectGrants.memberEntries().containsAll(Set.of(
                "home/home",
                "agents/agents",
                "agents/agents-agent-settings",
                "agents/agents-agent-detail",
                "dashboards/dashboards-main",
                "schedules/schedules-tasks")));
        assertTrue(DomainDefaultObjectGrants.userEntries().stream()
                .noneMatch(DomainDefaultObjectGrants.memberEntries()::contains));
        assertTrue(DomainDefaultObjectGrants.administratorRoleEntries().stream()
                .noneMatch(DomainDefaultObjectGrants.memberEntries()::contains));
        var union = new LinkedHashSet<>(DomainDefaultObjectGrants.memberEntries());
        union.addAll(DomainDefaultObjectGrants.administratorRoleEntries());
        assertEquals(DomainDefaultObjectGrants.allBuiltinEntries(), union);
    }

    @Test
    void upgradeContractMatchesSingleSourceOfTruth(@TempDir Path dir) throws Exception {
        Path contractFile = dir.resolve("permission-contract.json");
        var mapper = new ObjectMapper();
        LegacyAuthorizationUpgrade.writeContract(mapper, contractFile);

        var tree = mapper.readTree(contractFile.toFile());
        assertEquals(new TreeSet<>(DomainDefaultObjectGrants.allBuiltinEntries()), readStrings(tree.get("administratorEntries")));
        assertEquals(new TreeSet<>(DomainDefaultObjectGrants.memberEntries()), readStrings(tree.get("memberEntries")));
        assertEquals(
                DomainDefaultObjectGrants.administratorCreateKinds().stream().map(Enum::name).collect(Collectors.toCollection(TreeSet::new)),
                readStrings(tree.get("administratorCreateKinds")));
        assertEquals(
                DomainDefaultObjectGrants.memberCreateKinds().stream().map(Enum::name).collect(Collectors.toCollection(TreeSet::new)),
                readStrings(tree.get("memberCreateKinds")));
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

    private static Set<String> readStrings(com.fasterxml.jackson.databind.JsonNode array) {
        assertNotNull(array);
        assertTrue(array.isArray());
        var result = new TreeSet<String>();
        array.forEach(node -> result.add(node.asText()));
        return result;
    }
}
