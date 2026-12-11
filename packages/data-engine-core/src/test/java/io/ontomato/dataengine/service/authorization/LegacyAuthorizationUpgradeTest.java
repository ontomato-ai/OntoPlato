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
        verify(presets).initialize("d", List.of(OntologyAgentStore.RETRIEVER));
        verify(presets).initialize("d", workbenchPresets);
        verifyNoMoreInteractions(presets);
    }

    @Test
    void convertsLegacyOperationsUnderTheThreeNonWideningRules() {
        var operations = testManagementOperations();
        var candidates = List.of(
                // Rule 1: full group (READ + CHANGE) -> CHANGE, exact
                managementCandidate("skills.library.read", Map.of("u1", List.of("p-skills"))),
                managementCandidate("skills.library.change", Map.of("u1", List.of("p-skills"))),
                // Rule 1: full READ only on mixed group -> READ, exact
                managementCandidate("ontology-model.read", Map.of("u1", List.of("p-model"))),
                // Rule 2: all CHANGE ops without all READ ops (mcp omits mcp.published.read) -> CHANGE + changeImpliesRead
                managementCandidate("mcp.services.read", Map.of("u1", List.of("p-mcp"))),
                managementCandidate("mcp.services.change", Map.of("u1", List.of("p-mcp"))),
                // Rule 2: all CHANGE ops with zero READ ops -> CHANGE + changeImpliesRead
                managementCandidate("skills.library.change", Map.of("u1", List.of("p-change-only"))),
                // Rule 3: partial CHANGE (even with all READ) -> not granted + reconfigurationRequired
                managementCandidate("settings.a.read", Map.of("u1", List.of("p-settings"))),
                managementCandidate("settings.a.change", Map.of("u1", List.of("p-settings"))),
                // Rule 3: partial READ -> not granted + reconfigurationRequired
                managementCandidate("records.audit.read", Map.of("u1", List.of("p-records"))));

        var conversion = LegacyAuthorizationUpgrade.convertManagementCandidates(candidates, operations);

        assertEquals(Map.of(
                "p-skills", Map.of("skills", ManagementOperations.Access.CHANGE),
                "p-model", Map.of("ontology-model", ManagementOperations.Access.READ),
                "p-mcp", Map.of("mcp", ManagementOperations.Access.CHANGE),
                "p-change-only", Map.of("skills", ManagementOperations.Access.CHANGE)),
                conversion.grantsByPolicy());

        var byPolicy = conversion.policyConversions().stream()
                .collect(java.util.stream.Collectors.toMap(
                        LegacyAuthorizationUpgrade.PolicyConversion::policyId,
                        LegacyAuthorizationUpgrade.PolicyConversion::conversion));

        assertTrue(byPolicy.get("p-skills").changeImpliesRead().isEmpty());
        assertTrue(byPolicy.get("p-skills").reconfigurationRequired().isEmpty());
        assertTrue(byPolicy.get("p-model").changeImpliesRead().isEmpty());
        assertTrue(byPolicy.get("p-model").reconfigurationRequired().isEmpty());

        var mcpChange = byPolicy.get("p-mcp").changeImpliesRead().getFirst();
        assertEquals("mcp", mcpChange.groupId());
        assertEquals(Set.of("mcp.services.read", "mcp.services.change"), mcpChange.originalOperations());
        assertEquals(Set.of("mcp.published.read"), mcpChange.addedReadOperations());

        var changeOnly = byPolicy.get("p-change-only").changeImpliesRead().getFirst();
        assertEquals("skills", changeOnly.groupId());
        assertEquals(Set.of("skills.library.change"), changeOnly.originalOperations());
        assertEquals(Set.of("skills.library.read"), changeOnly.addedReadOperations());

        var settingsReconfig = byPolicy.get("p-settings").reconfigurationRequired().getFirst();
        assertEquals("settings", settingsReconfig.groupId());
        assertEquals(Set.of("settings.a.read", "settings.a.change"), settingsReconfig.originalOperations());

        var recordsReconfig = byPolicy.get("p-records").reconfigurationRequired().getFirst();
        assertEquals("records", recordsReconfig.groupId());
        assertEquals(Set.of("records.audit.read"), recordsReconfig.originalOperations());
    }

    @Test
    void upgradeCommitsAcceptedGroupDifferencesAndEmitsBothReportSections() throws Exception {
        var transactions = immediateTransaction();
        var store = mock(JdbcAuthorizationStore.class);
        when(store.domainPolicy("d")).thenReturn(new PolicyRef("member", "member-policy", PolicyKind.OBJECT));
        var authority = mock(AuthorizationService.class);
        var subject = mock(SubjectContext.class);
        when(authority.resolveSubject(new VerifiedIdentity("d", "u1", CredentialLimit.UNRESTRICTED))).thenReturn(subject);
        when(authority.resolveData(subject, new Data(List.of()))).thenReturn(new UserDataPermission());
        // mcp gets CHANGE (so both mcp.services.change and implied mcp.published.read are allowed)
        when(authority.decide(subject, new Management("mcp.services.read"))).thenReturn(Decision.ALLOWED);
        when(authority.decide(subject, new Management("mcp.services.change"))).thenReturn(Decision.ALLOWED);
        when(authority.decide(subject, new Management("mcp.published.read"))).thenReturn(Decision.ALLOWED);
        // records is partial -> not granted -> denied
        when(authority.decide(subject, new Management("records.audit.read")))
                .thenReturn(Decision.denied("MANAGEMENT_FORBIDDEN", "No grant"));

        var upgrade = new LegacyAuthorizationUpgrade(null, transactions, null, null, null, null, store,
                authority, mock(AuthorizationPolicies.class), testManagementOperations(),
                mock(PresetAgentPolicies.class), null, mock(ApplicationEntryPolicies.class));

        var mcpRead = managementCandidate("mcp.services.read", Map.of("u1", List.of("p-mcp")));
        var mcpChange = managementCandidate("mcp.services.change", Map.of("u1", List.of("p-mcp")));
        // mcp.published.read was NOT in oldAudience/expected, but becomes allowed via CHANGE implying READ
        var mcpPublished = new LegacyAuthorizationUpgrade.Candidate(
                "cand-mcp-published",
                new LegacyAuthorizationUpgrade.Target("MANAGEMENT", "mcp.published.read", null, null, null),
                List.of(), false, false, Set.of(), Set.of(), Map.of());
        var recordsAudit = managementCandidate("records.audit.read", Map.of("u1", List.of("p-records")));

        var person = new LegacyAuthorizationUpgrade.Person("u1", true, false, false, List.of("role-ops"), List.of());
        var domain = new LegacyAuthorizationUpgrade.DomainPlan("d", "admin", List.of(), List.of(person),
                List.of(mcpRead, mcpChange, mcpPublished, recordsAudit), List.of());
        var text = new StringWriter();

        LegacyAuthorizationUpgrade.ManagementGroupReport report;
        try (var output = new BufferedWriter(text)) {
            report = upgrade.run(new LegacyAuthorizationUpgrade.Plan(List.of(domain)), new ObjectMapper(), output);
        }

        // Rule 2 granted mcp:CHANGE; Rule 3 did NOT grant records
        verify(store).grantManagementGroup("d", "p-mcp", "mcp", ManagementOperations.Access.CHANGE);
        verify(store, never()).grantManagementGroup(eq("d"), eq("p-records"), any(), any());

        // JSONL records accepted outcomes instead of candidate-mismatch
        String jsonl = text.toString();
        assertFalse(jsonl.contains("candidate-mismatch"), jsonl);
        assertTrue(jsonl.contains("\"outcome\":\"change-implies-read\""), jsonl);
        assertTrue(jsonl.contains("\"outcome\":\"reconfiguration-required\""), jsonl);

        // Report contains both required sections with affected roles, user count, and note
        assertEquals(1, report.changeImpliesRead().size());
        var implied = report.changeImpliesRead().getFirst();
        assertEquals("mcp", implied.groupId());
        assertEquals(List.of("mcp.published.read"), implied.addedReadOperations());
        assertEquals(List.of("role-ops"), implied.affectedRoleIds());
        assertEquals(1, implied.affectedUserCount());

        assertEquals(1, report.reconfigurationRequired().size());
        var reconfig = report.reconfigurationRequired().getFirst();
        assertEquals("records", reconfig.groupId());
        assertEquals(List.of("records.audit.read"), reconfig.originalOperations());
        assertEquals(List.of("role-ops"), reconfig.affectedRoleIds());
        assertEquals(1, reconfig.affectedUserCount());
        assertEquals("需要管理员重新配置", reconfig.note());

        String markdown = report.toMarkdown();
        assertTrue(markdown.contains("## 更改连带查看"), markdown);
        assertTrue(markdown.contains("## 需要重新配置的组"), markdown);
        assertTrue(markdown.contains("需要管理员重新配置"), markdown);
        assertTrue(markdown.contains("mcp.published.read"), markdown);
        assertTrue(markdown.contains("records.audit.read"), markdown);

        var tempDir = java.nio.file.Files.createTempDirectory("upgrade-report-test");
        try {
            var resultsPath = tempDir.resolve("permission-results.jsonl");
            LegacyAuthorizationUpgrade.writeManagementGroupReportFiles(resultsPath, report, new ObjectMapper());
            assertTrue(java.nio.file.Files.exists(tempDir.resolve("permission-results.management-groups.json")));
            assertTrue(java.nio.file.Files.exists(tempDir.resolve("permission-results.management-groups.md")));
        } finally {
            java.nio.file.Files.walk(tempDir)
                    .sorted(java.util.Comparator.reverseOrder())
                    .forEach(p -> p.toFile().delete());
        }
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
                new ManagementOperations.Operation("records.audit.read", "Read audit", ManagementOperations.Access.READ),
                new ManagementOperations.Operation("records.monitoring.read", "Read monitoring", ManagementOperations.Access.READ),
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

    @Test
    void v419MappedManagementOperationsConvertToExactGroupsUnderSplitCatalog() throws Exception {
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

            var catalog = context.getBean(ManagementOperations.class);
            var rules = new ObjectMapper().readTree(rulesStream);
            var mappedOps = new java.util.ArrayList<String>();
            for (var rule : rules) {
                var target = rule.get("target");
                if ("MANAGEMENT".equals(target.get("kind").asText())) {
                    mappedOps.add(target.get("key").asText());
                }
            }

            var converted = catalog.convertLegacyOperations(mappedOps);
            assertEquals(Map.of(
                    "audit-logs", ManagementOperations.Access.READ,
                    "live-logs", ManagementOperations.Access.READ,
                    "mcp", ManagementOperations.Access.CHANGE,
                    "ontology-model", ManagementOperations.Access.READ,
                    "settings", ManagementOperations.Access.CHANGE,
                    "skills", ManagementOperations.Access.CHANGE),
                    converted.grants());
            assertTrue(converted.changeImpliesRead().isEmpty(),
                    "Expected zero change-implies-read after group split, got: " + converted.changeImpliesRead());
            assertTrue(converted.reconfigurationRequired().isEmpty(),
                    "Expected zero reconfiguration-required for full v419 mappings, got: " + converted.reconfigurationRequired());

            // A 4.1.9 role with system-config menu + only read APIs still gets partial settings because
            // settings.connections.test has apiAll=[] and Access.CHANGE, so partial settings roles remain Rule 3.
            var systemConfigNoExtraApis = new java.util.ArrayList<String>();
            for (var rule : rules) {
                var target = rule.get("target");
                if (!"MANAGEMENT".equals(target.get("kind").asText())) continue;
                var menus = new java.util.HashSet<String>();
                rule.path("menuAll").forEach(node -> menus.add(node.asText()));
                if (menus.contains("system-config") && rule.path("apiAll").isEmpty()) {
                    systemConfigNoExtraApis.add(target.get("key").asText());
                }
            }
            var partialSettings = catalog.convertLegacyOperations(systemConfigNoExtraApis);
            assertTrue(partialSettings.grants().isEmpty());
            assertTrue(partialSettings.changeImpliesRead().isEmpty());
            assertEquals(1, partialSettings.reconfigurationRequired().size());
            assertEquals("settings", partialSettings.reconfigurationRequired().getFirst().groupId());
        }
    }

    @Test
    void v419PermissionMappingsNeverLandInMemberApiKeysAndMembersConversionMatchesPreSplit() throws Exception {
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

            var splitCatalog = context.getBean(ManagementOperations.class);
            var preSplitCatalog = new ManagementOperations(List.of(() -> splitCatalog.list().stream()
                    .map(op -> "member-api-keys".equals(op.group())
                            ? new ManagementOperations.Operation(op.id(), op.name(), op.access(), "members")
                            : op)
                    .toList()));

            var rules = new ObjectMapper().readTree(rulesStream);
            var mappedOps = new java.util.ArrayList<String>();
            for (var rule : rules) {
                var target = rule.get("target");
                if (!"MANAGEMENT".equals(target.get("kind").asText())) continue;
                String opId = target.get("key").asText();
                var op = splitCatalog.require(opId);
                assertNotEquals("member-api-keys", op.group(),
                        "v4.1.9 mappings must never automatically grant member-api-keys: " + opId);
                assertFalse(opId.startsWith("members."),
                        "Adding a members.* management operation to v4.1.9 mappings requires reviewing the member-api-keys split: " + opId);
                mappedOps.add(opId);
            }

            var preSplitConverted = preSplitCatalog.convertLegacyOperations(mappedOps);
            var splitConverted = splitCatalog.convertLegacyOperations(mappedOps);
            assertEquals(preSplitConverted, splitConverted,
                    "Splitting member-api-keys out of members must not change v4.1.9 upgrade conversion");
            assertFalse(splitConverted.grants().containsKey("member-api-keys"));
            assertFalse(splitConverted.grants().containsKey("members"));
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
