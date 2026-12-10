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
        var upgrade = new LegacyAuthorizationUpgrade(null, transactions, null, null, null, null, store,
                authority, mock(AuthorizationPolicies.class), presets, null, entries);
        var workbenchPresets = List.of("regular", "analysis", "knowledge", "builder", "diagnosis");
        var target = new LegacyAuthorizationUpgrade.Target("MANAGEMENT", "skills.library.read", null, null, null);
        var candidate = new LegacyAuthorizationUpgrade.Candidate("skill", target, List.of(), false, false,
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
        verify(authority).decide(subject, new Management("skills.library.read"));
        verify(entries).initializeDomainMemberDefaults("d");
        verify(presets).initialize("d", List.of(OntologyAgentStore.RETRIEVER), false);
        verify(presets).initialize("d", workbenchPresets, true);
        verifyNoMoreInteractions(presets);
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

    @Test
    void v419PermissionMappingsCoverEverySettingsOperationUnderSystemConfig() throws Exception {
        try (var context = new AnnotationConfigApplicationContext();
             var rulesStream = LegacyAuthorizationUpgrade.class.getResourceAsStream("/authorization/v419-permission-mappings.json")) {
            var scanner = new ClassPathBeanDefinitionScanner(context, false);
            scanner.addIncludeFilter(new AssignableTypeFilter(ManagementOperations.Contributor.class));
            scanner.scan("io.ontomato.dataengine");
            context.registerBean(ObjectMapper.class, () -> new ObjectMapper());
            context.registerBean(ManagementRequestAccess.class, () -> mock(ManagementRequestAccess.class));
            context.registerBean(AuthorizationService.class, () -> mock(AuthorizationService.class));
            context.register(ManagementOperations.class);
            context.refresh();

            var operations = context.getBean(ManagementOperations.class).list();
            var registeredIds = operations.stream().map(ManagementOperations.Operation::id).collect(Collectors.toSet());
            var settingsIds = operations.stream()
                    .filter(op -> "settings".equals(op.group()))
                    .map(ManagementOperations.Operation::id)
                    .collect(Collectors.toSet());

            var rules = new ObjectMapper().readTree(rulesStream);
            var mappedSettings = new java.util.HashSet<String>();
            for (var rule : rules) {
                var target = rule.get("target");
                if (!"MANAGEMENT".equals(target.get("kind").asText())) continue;
                String opId = target.get("key").asText();
                assertTrue(registeredIds.contains(opId), "Unknown management operation in v419 mappings: " + opId);
                if (settingsIds.contains(opId)) {
                    var menus = new java.util.HashSet<String>();
                    rule.path("menuAll").forEach(node -> menus.add(node.asText()));
                    assertEquals(Set.of("system-config"), menus, "Expected system-config menu requirement for " + opId);
                    mappedSettings.add(opId);
                }
            }
            assertEquals(settingsIds, mappedSettings);
        }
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
