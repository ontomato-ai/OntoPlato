package io.ontomato.dataengine.service.authorization;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import java.io.BufferedWriter;
import java.io.StringWriter;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentMatchers;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.TransactionStatus;
import org.springframework.transaction.support.TransactionTemplate;

class LegacyAuthorizationUpgradeTest {
    @Test
    void refusesToCommitWhenFormalDecisionDiffersFromPlan() {
        var transactions = immediateTransaction();
        var store = mock(JdbcAuthorizationStore.class);
        when(store.domainPolicy("d")).thenReturn(new PolicyRef("member", "member-policy", PolicyKind.OBJECT));
        var authority = mock(AuthorizationService.class);
        var subject = mock(SubjectContext.class);
        when(authority.resolveSubject(new VerifiedIdentity("d", "u", CredentialLimit.UNRESTRICTED))).thenReturn(subject);
        when(authority.resolveData(subject, new Data(List.of()))).thenReturn(new UserDataPermission());
        when(authority.decide(subject, new Management("skills.library.read")))
                .thenReturn(Decision.denied("MANAGEMENT_FORBIDDEN", "No grant"));
        var presets = mock(PresetAgentPolicies.class);
        var entries = mock(ApplicationEntryPolicies.class);
        var operations = testManagementOperations();
        var upgrade = new LegacyAuthorizationUpgrade(null, transactions, null, null, null, null, store,
                authority, mock(AuthorizationPolicies.class), operations, presets, null, entries);
        var workbenchPresets = List.of("regular", "analysis", "knowledge", "builder", "diagnosis");
        var target = new LegacyAuthorizationUpgrade.Target("MANAGEMENT", "skills.library.read", null, null, null);
        var candidate = new LegacyAuthorizationUpgrade.Candidate("skill", target, List.of("p"), false, false,
                Set.of("u"), Set.of("u"), Map.of("u", List.of("p")));
        var person = new LegacyAuthorizationUpgrade.Person("u", true, false, false, List.of("r"), List.of());
        var domain = new LegacyAuthorizationUpgrade.DomainPlan("d", "admin", workbenchPresets, List.of(person), List.of(candidate), List.of());
        var plan = new LegacyAuthorizationUpgrade.Plan(List.of(domain));
        var text = new StringWriter();

        try (var output = new BufferedWriter(text)) {
            assertThrows(IllegalStateException.class, () -> upgrade.run(plan, new ObjectMapper(), output));
        } catch (java.io.IOException error) {
            throw new AssertionError(error);
        }
        assertTrue(text.toString().contains("candidate-mismatch"));
        verify(store).grantManagementGroup("d", "p", "skills", ManagementOperations.Access.READ);
        verify(authority).decide(subject, new Management("skills.library.read"));
        verify(entries).initializeDomainMemberDefaults("d");
        verify(presets).initialize("d", List.of(OntologyAgentStore.RETRIEVER), false);
        verify(presets).initialize("d", workbenchPresets, true);
        verifyNoMoreInteractions(presets);
    }

    @Test
    void convertsEquivalentManagementGroupsAndRefusesToWidenPartialGroups() {
        var operations = testManagementOperations();
        var candidates = List.of(
                // Equivalent mixed group (READ + CHANGE) -> CHANGE
                managementCandidate("skills.library.read", Map.of("u1", List.of("p-skills"))),
                managementCandidate("skills.library.change", Map.of("u1", List.of("p-skills"))),
                // Equivalent READ on mixed group -> READ
                managementCandidate("ontology-model.read", Map.of("u1", List.of("p-model"))),
                // Non-equivalent partial group (mcp omits mcp.published.read) -> do not widen, drop all 4
                managementCandidate("mcp.services.read", Map.of("u1", List.of("p-mcp"))),
                managementCandidate("mcp.services.change", Map.of("u1", List.of("p-mcp"))),
                // Non-equivalent mixed group with all READ + partial CHANGE -> grants READ, drops partial CHANGE
                managementCandidate("settings.a.read", Map.of("u1", List.of("p-settings"))),
                managementCandidate("settings.a.change", Map.of("u1", List.of("p-settings"))),
                // Non-equivalent CHANGE-only without READ on mixed group -> do not widen to READ
                managementCandidate("skills.library.change", Map.of("u1", List.of("p-change-only"))));

        var conversion = LegacyAuthorizationUpgrade.convertManagementCandidates(candidates, operations);

        assertEquals(Map.of(
                "p-skills", Map.of("skills", ManagementOperations.Access.CHANGE),
                "p-model", Map.of("ontology-model", ManagementOperations.Access.READ),
                "p-settings", Map.of("settings", ManagementOperations.Access.READ)),
                conversion.grantsByPolicy());

        assertEquals(3, conversion.differences().size());
        var byPolicy = conversion.differences().stream()
                .collect(java.util.stream.Collectors.toMap(
                        LegacyAuthorizationUpgrade.ManagementGroupDifference::policyId, d -> d));

        var mcpDiff = byPolicy.get("p-mcp");
        assertEquals("mcp", mcpDiff.groupId());
        assertNull(mcpDiff.grantedAccess());
        assertEquals(Set.of("mcp.services.read", "mcp.services.change"), mcpDiff.droppedOperations());
        assertEquals(Set.of("mcp.published.read"), mcpDiff.wouldWidenIfRead());
        assertEquals(Set.of("mcp.published.read"), mcpDiff.wouldWidenIfChange());

        var settingsDiff = byPolicy.get("p-settings");
        assertEquals("settings", settingsDiff.groupId());
        assertEquals(ManagementOperations.Access.READ, settingsDiff.grantedAccess());
        assertEquals(Set.of("settings.a.change"), settingsDiff.droppedOperations());
        assertEquals(Set.of("settings.b.change"), settingsDiff.wouldWidenIfChange());

        var changeOnlyDiff = byPolicy.get("p-change-only");
        assertEquals("skills", changeOnlyDiff.groupId());
        assertNull(changeOnlyDiff.grantedAccess());
        assertEquals(Set.of("skills.library.change"), changeOnlyDiff.droppedOperations());
        assertEquals(Set.of("skills.library.read"), changeOnlyDiff.wouldWidenIfChange());
    }

    @Test
    void upgradeRefusesToSilentlyNarrowWhenNonEquivalentGroupDropsLegacyOperation() {
        var transactions = immediateTransaction();
        var store = mock(JdbcAuthorizationStore.class);
        when(store.domainPolicy("d")).thenReturn(new PolicyRef("member", "member-policy", PolicyKind.OBJECT));
        var authority = mock(AuthorizationService.class);
        var subject = mock(SubjectContext.class);
        when(authority.resolveSubject(new VerifiedIdentity("d", "u", CredentialLimit.UNRESTRICTED))).thenReturn(subject);
        when(authority.resolveData(subject, new Data(List.of()))).thenReturn(new UserDataPermission());
        when(authority.decide(subject, new Management("mcp.services.read")))
                .thenReturn(Decision.denied("MANAGEMENT_FORBIDDEN", "No grant"));
        var upgrade = new LegacyAuthorizationUpgrade(null, transactions, null, null, null, null, store,
                authority, mock(AuthorizationPolicies.class), testManagementOperations(),
                mock(PresetAgentPolicies.class), null, mock(ApplicationEntryPolicies.class));
        var candidate = managementCandidate("mcp.services.read", Map.of("u", List.of("p-mcp")));
        var person = new LegacyAuthorizationUpgrade.Person("u", true, false, false, List.of("r"), List.of());
        var domain = new LegacyAuthorizationUpgrade.DomainPlan("d", "admin", List.of(), List.of(person), List.of(candidate), List.of());
        var text = new StringWriter();

        try (var output = new BufferedWriter(text)) {
            assertThrows(IllegalStateException.class, () -> upgrade.run(
                    new LegacyAuthorizationUpgrade.Plan(List.of(domain)), new ObjectMapper(), output));
        } catch (java.io.IOException error) {
            throw new AssertionError(error);
        }
        verify(store, never()).grantManagementGroup(any(), any(), any(), any());
        assertTrue(text.toString().contains("non-equivalent-management-group:mcp"));
    }

    private static LegacyAuthorizationUpgrade.Candidate managementCandidate(String opId, Map<String, List<String>> policies) {
        var postIds = policies.values().stream().flatMap(List::stream).distinct().toList();
        return new LegacyAuthorizationUpgrade.Candidate(
                "cand-" + opId,
                new LegacyAuthorizationUpgrade.Target("MANAGEMENT", opId, null, null, null),
                postIds, false, false, policies.keySet(), policies.keySet(), policies);
    }

    private static ManagementOperations testManagementOperations() {
        return new ManagementOperations(List.of(() -> List.of(
                new ManagementOperations.Operation("skills.library.read", "Read skills", ManagementOperations.Access.READ),
                new ManagementOperations.Operation("skills.library.change", "Change skills", ManagementOperations.Access.CHANGE),
                new ManagementOperations.Operation("ontology-model.read", "Read model", ManagementOperations.Access.READ),
                new ManagementOperations.Operation("ontology-model.change", "Change model", ManagementOperations.Access.CHANGE),
                new ManagementOperations.Operation("mcp.services.read", "Read MCP", ManagementOperations.Access.READ),
                new ManagementOperations.Operation("mcp.published.read", "Read published MCP", ManagementOperations.Access.READ),
                new ManagementOperations.Operation("mcp.services.change", "Change MCP", ManagementOperations.Access.CHANGE),
                new ManagementOperations.Operation("settings.a.read", "Read A", ManagementOperations.Access.READ),
                new ManagementOperations.Operation("settings.a.change", "Change A", ManagementOperations.Access.CHANGE),
                new ManagementOperations.Operation("settings.b.change", "Change B", ManagementOperations.Access.CHANGE))));
    }

    @Test
    void memberDefaultInitializationGrantsTheShippedDomainEntriesAndCreates() {
        var members = mock(DomainMemberPolicy.class);
        var store = mock(JdbcAuthorizationStore.class);
        when(members.require("d")).thenReturn(new PolicyRef("member", "member-policy", PolicyKind.OBJECT));
        var entries = new ApplicationEntryPolicies(members, store, null, null);

        entries.initializeDomainMemberDefaults("d");

        DomainDefaultObjectGrants.memberEntries()
                .forEach(key -> verify(store).grantObject(new ObjectGrant("member-policy",
                        new ObjectTarget("d", Kind.ENTRY, key), Verb.ENTER, null)));
        DomainDefaultObjectGrants.memberCreateKinds()
                .forEach(kind -> verify(store).grantObject(new ObjectGrant("member-policy",
                        new ObjectTarget("d", kind, ""), Verb.CREATE, null)));
        verifyNoMoreInteractions(store);
    }

    @Test
    void preparationGrantsAllMemberCreateKindsInEachExistingDomain() {
        var jdbc = mock(JdbcTemplate.class);
        when(jdbc.queryForList("SELECT id FROM sys_domain ORDER BY id", String.class)).thenReturn(List.of("a", "b"));
        var store = mock(JdbcAuthorizationStore.class);
        when(store.domainPolicy("a")).thenReturn(new PolicyRef("a-member", "a-policy", PolicyKind.OBJECT));
        when(store.domainPolicy("b")).thenReturn(new PolicyRef("b-member", "b-policy", PolicyKind.OBJECT));

        LegacyAuthorizationUpgrade.prepareTriggerCreate(jdbc, immediateTransaction(), store);

        verify(store).domainPolicy("a");
        verify(store).domainPolicy("b");
        for (Kind kind : DomainDefaultObjectGrants.memberCreateKinds()) {
            verify(store).grantObject(new ObjectGrant("a-policy", new ObjectTarget("a", kind, ""), Verb.CREATE, null));
            verify(store).grantObject(new ObjectGrant("b-policy", new ObjectTarget("b", kind, ""), Verb.CREATE, null));
        }
        verifyNoMoreInteractions(store);
    }

    private static TransactionTemplate immediateTransaction() {
        var transactions = mock(TransactionTemplate.class);
        doAnswer(call -> {
            var work = call.<java.util.function.Consumer<TransactionStatus>>getArgument(0);
            work.accept(mock(TransactionStatus.class));
            return null;
        }).when(transactions).executeWithoutResult(ArgumentMatchers.any());
        return transactions;
    }
}
