package io.ontomato.dataengine.service.authorization;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.authorization.ManagementOperations.Access;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.ClassPathBeanDefinitionScanner;
import org.springframework.core.type.filter.AssignableTypeFilter;

class ManagementOperationsCatalogTest {
    @Test
    void everyRegisteredOperationHasANameAndGroupAndGroupsDeclareActualLevels() {
        try (var context = new AnnotationConfigApplicationContext()) {
            var scanner = new ClassPathBeanDefinitionScanner(context, false);
            scanner.addIncludeFilter(new AssignableTypeFilter(ManagementOperations.Contributor.class));
            scanner.scan("io.ontomato.dataengine");
            context.registerBean(ObjectMapper.class, () -> new ObjectMapper());
            context.registerBean(ManagementRequestAccess.class, () -> mock(ManagementRequestAccess.class));
            context.registerBean(AuthorizationService.class, () -> mock(AuthorizationService.class));
            context.register(ManagementOperations.class);
            context.refresh();

            var catalog = context.getBean(ManagementOperations.class);
            var operations = catalog.list();
            var groups = catalog.groups();
            assertFalse(operations.isEmpty(), "Management operation catalog is empty");
            assertFalse(groups.isEmpty(), "Management function group catalog is empty");
            for (var operation : operations) {
                assertFalse(operation.name().isBlank(), operation.id() + " has no name");
                assertFalse(operation.group().isBlank(), operation.id() + " has no group");
            }
            int groupedCount = 0;
            for (var group : groups) {
                assertFalse(group.groupId().isBlank());
                assertFalse(group.operations().isEmpty(), group.groupId() + " has no operations");
                var actualLevels = group.operations().stream()
                        .map(ManagementOperations.Operation::access)
                        .collect(Collectors.toSet());
                assertEquals(actualLevels, Set.copyOf(group.levels()), group.groupId() + " levels mismatch");
                groupedCount += group.operationCount();
            }
            assertEquals(operations.size(), groupedCount);

            var byGroup = operations.stream().collect(Collectors.groupingBy(
                    ManagementOperations.Operation::group,
                    Collectors.mapping(ManagementOperations.Operation::id, Collectors.toSet())));
            assertEquals(Set.of("mcp.published.read"), byGroup.get("published-mcp"));
            assertEquals(
                    Set.of("mcp.services.read", "mcp.services.create", "mcp.services.change", "mcp.services.delete"),
                    byGroup.get("mcp"));
            assertEquals(Set.of("ops.logs.read"), byGroup.get("live-logs"));
            assertFalse(byGroup.get("ops").contains("ops.logs.read"));
            assertEquals(Set.of("records.audit.read"), byGroup.get("audit-logs"));
            assertEquals(
                    Set.of("records.monitoring.read", "records.monitoring.config.read", "records.monitoring.logs.read"),
                    byGroup.get("system-monitoring"));
            assertFalse(byGroup.containsKey("records"));
            assertEquals(
                    Set.of("members.api-keys.issue-batch", "members.api-keys.revoke"),
                    byGroup.get("member-api-keys"));
            assertTrue(byGroup.get("members").contains("members.api-keys.inspect"));
            assertFalse(byGroup.get("members").contains("members.api-keys.issue-batch"));
            assertFalse(byGroup.get("members").contains("members.api-keys.revoke"));
            var settingsIds = operations.stream()
                    .map(ManagementOperations.Operation::id)
                    .filter(id -> id.startsWith("settings."))
                    .collect(Collectors.toSet());
            assertTrue(settingsIds.size() > 0);
            assertEquals(settingsIds, byGroup.get("settings"));

            for (String readOnlyGroup : List.of("published-mcp", "live-logs", "audit-logs", "system-monitoring")) {
                var group = catalog.requireGroup(readOnlyGroup);
                assertEquals(List.of(Access.READ), group.levels(), readOnlyGroup);
                assertTrue(group.supportsRead(), readOnlyGroup);
                assertFalse(group.supportsChange(), readOnlyGroup);
                assertThrows(IllegalArgumentException.class, () -> catalog.requireGroupGrant(readOnlyGroup, Access.CHANGE));
            }
            var memberApiKeys = catalog.requireGroup("member-api-keys");
            assertEquals(List.of(Access.CHANGE), memberApiKeys.levels());
            assertFalse(memberApiKeys.supportsRead());
            assertTrue(memberApiKeys.supportsChange());
            assertThrows(IllegalArgumentException.class, () -> catalog.requireGroupGrant("member-api-keys", Access.READ));

            var orderedGroupIds = groups.stream().map(ManagementOperations.Group::groupId).toList();
            assertEquals(orderedGroupIds.indexOf("members") + 1, orderedGroupIds.indexOf("member-api-keys"),
                    "member-api-keys must appear immediately after members");
            assertThrows(IllegalArgumentException.class, () -> catalog.requireGroup("records"));

            var authorization = catalog.requireGroup("authorization");
            assertEquals(List.of(Access.READ, Access.CHANGE), authorization.levels());
            assertTrue(Access.CHANGE.satisfies(Access.READ));
            assertFalse(Access.READ.satisfies(Access.CHANGE));
        }
    }
}
