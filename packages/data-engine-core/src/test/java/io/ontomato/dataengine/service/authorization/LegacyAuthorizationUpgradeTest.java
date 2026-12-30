package io.ontomato.dataengine.service.authorization;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.io.BufferedWriter;
import java.io.StringWriter;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;
import org.mockito.ArgumentMatchers;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.ClassPathBeanDefinitionScanner;
import org.springframework.core.type.filter.AssignableTypeFilter;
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
        var reconfiguration = mock(SavePermissionReconfiguration.class);
        var initializer = mock(io.ontomato.dataengine.productstorage.PresetAgentInitializer.class);
        var upgrade = new LegacyAuthorizationUpgrade(null, transactions, null, null, null, null, store,
                authority, mock(AuthorizationPolicies.class), reconfiguration, presets, null, entries, initializer);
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
        verify(store).grantManagementOperation("d", "p", "skills.library.read");
        verify(authority).decide(subject, new Management("skills.library.read"));
        verify(entries).initializeDomainMemberDefaults("d");
        verify(entries, never()).recordCurrentBuiltinBaseline();
        verify(presets).initialize("d", workbenchPresets);
        verifyNoMoreInteractions(presets);
    }

    @Test
    void recordsCurrentBuiltinBaselineInsideTransactionAfterVerificationSucceeds() throws Exception {
        var transactions = immediateTransaction();
        var store = mock(JdbcAuthorizationStore.class);
        when(store.domainPolicy("d")).thenReturn(new PolicyRef("member", "member-policy", PolicyKind.OBJECT));
        var authority = mock(AuthorizationService.class);
        var subject = mock(SubjectContext.class);
        when(authority.resolveSubject(new VerifiedIdentity("d", "u", CredentialLimit.UNRESTRICTED))).thenReturn(subject);
        when(authority.resolveData(subject, new Data(List.of()))).thenReturn(new UserDataPermission());
        when(authority.decide(subject, new Management("skills.library.read")))
                .thenReturn(Decision.ALLOWED);
        var presets = mock(PresetAgentPolicies.class);
        var entries = mock(ApplicationEntryPolicies.class);
        var reconfiguration = mock(SavePermissionReconfiguration.class);
        when(reconfiguration.read(List.of("d"))).thenReturn(List.of());
        var initializer = mock(io.ontomato.dataengine.productstorage.PresetAgentInitializer.class);
        var upgrade = new LegacyAuthorizationUpgrade(null, transactions, null, null, null, null, store,
                authority, mock(AuthorizationPolicies.class), reconfiguration, presets, null, entries, initializer);
        var target = new LegacyAuthorizationUpgrade.Target("MANAGEMENT", "skills.library.read", null, null, null);
        var candidate = new LegacyAuthorizationUpgrade.Candidate("skill", target, List.of("p"), false, false,
                Set.of("u"), Set.of("u"), Map.of("u", List.of("p")));
        var person = new LegacyAuthorizationUpgrade.Person("u", true, false, false, List.of("r"), List.of());
        var domain = new LegacyAuthorizationUpgrade.DomainPlan("d", "admin", List.of(), List.of(person), List.of(candidate), List.of());
        var plan = new LegacyAuthorizationUpgrade.Plan(List.of(domain));
        var text = new StringWriter();

        try (var output = new BufferedWriter(text)) {
            upgrade.run(plan, new ObjectMapper(), output);
        }

        var order = inOrder(authority, entries);
        order.verify(authority).decide(subject, new Management("skills.library.read"));
        order.verify(entries).recordCurrentBuiltinBaseline();
    }

    @Test
    void reportKeepsSaveAndBothMissingEntryTargetsInTheSameSection() {
        var store = mock(JdbcAuthorizationStore.class);
        var policies = new ApplicationEntryPolicies(null, store, null, null, null, null);
        var missing = policies.grantEntryDependencies("d", "p", List.of(
                new GovernedEntryDependencies.Entry("ops/diagnosis", null, List.of(
                        new GovernedEntryDependencies.Dependency("AGENT", "preset:diagnosis", "USE", "diagnosis", true),
                        new GovernedEntryDependencies.Dependency("PROJECTION", "retired-form", "USE", null, true),
                        new GovernedEntryDependencies.Dependency("PANEL", "current-panel", "USE", null, false)))));
        verify(store).grantObject(new ObjectGrant("p", new ObjectTarget("d", Kind.PANEL, "current-panel"), Verb.USE, null));
        verify(store, times(1)).grantObject(any());

        var items = new java.util.ArrayList<SavePermissionReconfiguration.Item>(missing);
        items.add(new SavePermissionReconfiguration.Impact("d", "r", "Editors", Kind.METRIC, ObjectSave.METRIC));
        var markdown = new LegacyAuthorizationUpgrade.ManagementGroupReport(items).toMarkdown();
        assertTrue(markdown.contains("需要重新配置的组"));
        assertTrue(markdown.contains("| d | r | METRIC | metrics.save |"));
        assertTrue(markdown.contains("| d | p | ops/diagnosis | diagnosis |"));
        assertTrue(markdown.contains("| d | p | ops/diagnosis | PROJECTION/retired-form |"));
    }

    @Test
    void mappingsListReadOperationsDirectlyAndUseSaveTargets() throws Exception {
        var mapper = new ObjectMapper();
        try (var input = getClass().getResourceAsStream("/authorization/v419-permission-mappings.json")) {
            var rules = mapper.readTree(input);
            var settings = java.util.stream.StreamSupport.stream(rules.spliterator(), false)
                    .filter(rule -> "operation:settings.models.change".equals(rule.path("id").asText()))
                    .findFirst().orElseThrow();
            assertEquals(6, settings.required("targets").size());
            assertTrue(java.util.stream.StreamSupport.stream(rules.spliterator(), false)
                    .anyMatch(rule -> "settings/sandbox-egress".equals(rule.path("target").path("key").asText())));
            assertTrue(java.util.stream.StreamSupport.stream(rules.spliterator(), false)
                    .anyMatch(rule -> "operation:settings.egress.read".equals(rule.path("id").asText())));
            assertTrue(java.util.stream.StreamSupport.stream(rules.spliterator(), false)
                    .anyMatch(rule -> "operation:settings.egress.change".equals(rule.path("id").asText())));
            assertTrue(java.util.stream.StreamSupport.stream(rules.spliterator(), false)
                    .noneMatch(rule -> rule.path("id").asText().startsWith("create:")));
        }
    }

    @Test
    void writeContractExportsCatalogPresetAgentKinds(@TempDir Path tempDir) throws Exception {
        var mapper = new ObjectMapper();
        var output = tempDir.resolve("permission-contract.json");
        LegacyAuthorizationUpgrade.writeContract(mapper, output);
        var contract = mapper.readTree(Files.readString(output));
        var kinds = java.util.stream.StreamSupport.stream(contract.required("presetAgentKinds").spliterator(), false)
                .map(com.fasterxml.jackson.databind.JsonNode::asText)
                .toList();
        assertEquals(List.of("regular", "analysis", "knowledge-governance", "gewu-modeling", "gewu-knowledge",
                "app-builder", "ops-diagnosis", "retrieval", "taxis-project"),
                kinds);
    }

    private static TransactionTemplate immediateTransaction() {
        var transactions = mock(TransactionTemplate.class);
        when(transactions.execute(any())).thenAnswer(invocation ->
                invocation.<org.springframework.transaction.support.TransactionCallback<?>>getArgument(0)
                        .doInTransaction(mock(TransactionStatus.class)));
        return transactions;
    }
}
