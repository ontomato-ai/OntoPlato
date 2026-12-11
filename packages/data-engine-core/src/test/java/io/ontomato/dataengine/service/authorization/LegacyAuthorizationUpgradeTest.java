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
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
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
        verify(presets).initialize("d", List.of(OntologyAgentStore.RETRIEVER));
        verify(presets).initialize("d", workbenchPresets);
        verifyNoMoreInteractions(presets);
    }

    @Test
    void reportKeepsSaveAndMissingPresetItemsInTheSameSection() {
        var report = new LegacyAuthorizationUpgrade.ManagementGroupReport(List.of(
                new SavePermissionReconfiguration.Impact("d", "r", "Editors", Kind.METRIC, ObjectSave.METRIC),
                new SavePermissionReconfiguration.MissingPreset("d", "p", "ops/diagnosis", "diagnosis")));
        assertTrue(report.toMarkdown().contains("需要重新配置的组"));
        assertTrue(report.toMarkdown().contains("metrics.save"));
        assertTrue(report.toMarkdown().contains("ops/diagnosis"));
        assertFalse(report.toMarkdown().contains("更改连带查看"));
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
                    .noneMatch(rule -> rule.path("id").asText().startsWith("create:")));
        }
    }

    private static TransactionTemplate immediateTransaction() {
        var transactions = mock(TransactionTemplate.class);
        when(transactions.execute(any())).thenAnswer(invocation ->
                invocation.<org.springframework.transaction.support.TransactionCallback<?>>getArgument(0)
                        .doInTransaction(mock(TransactionStatus.class)));
        return transactions;
    }
}
