package io.ontomato.dataengine.service.authorization;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.ClassPathBeanDefinitionScanner;
import org.springframework.core.type.filter.AssignableTypeFilter;

class ManagementOperationsCatalogTest {
    @Test
    void everyRegisteredOperationHasOneNamedCatalogueGroup() {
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
            var owner = new AuthorizationPolicies(null, catalog, null, null, null, null, null, null);
            org.springframework.test.util.ReflectionTestUtils.setField(owner, "mappings",
                    mock(org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping.class));
            var groups = owner.managementOperationCatalog(
                    io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy.of("en")).groups();
            assertFalse(operations.isEmpty(), "Management operation catalog is empty");
            assertFalse(groups.isEmpty(), "Management function group catalog is empty");
            for (var operation : operations) {
                assertFalse(operation.name().isBlank(), operation.id() + " has no name");
                assertFalse(operation.group().isBlank(), operation.id() + " has no group");
            }
            int groupedCount = groups.stream().mapToInt(group -> group.operations().size()).sum();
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

            var order = groups.stream().map(AuthorizationPolicies.ManagementGroupItem::id).toList();
            assertEquals(order.indexOf("members") + 1, order.indexOf("member-api-keys"),
                    "member-api-keys must appear immediately after members");
            assertFalse(order.contains("records"));

            var operationsById = operations.stream().collect(Collectors.toMap(
                    ManagementOperations.Operation::id, operation -> operation));
            for (String opId : DomainDefaultObjectGrants.userManagementOperations()) {
                var operation = operationsById.get(opId);
                assertNotNull(operation, "Default user management operation is not registered: " + opId);
                assertEquals(ManagementOperations.Access.READ, operation.access(),
                        "Default user management operation must be read-only: " + opId);
            }
        }
    }
}
