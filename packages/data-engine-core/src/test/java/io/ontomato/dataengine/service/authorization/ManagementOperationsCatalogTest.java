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

            var records = catalog.requireGroup("records");
            assertEquals(List.of(Access.READ), records.levels());
            assertTrue(records.supportsRead());
            assertFalse(records.supportsChange());
            assertThrows(IllegalArgumentException.class, () -> catalog.requireGroupGrant("records", Access.CHANGE));

            var authorization = catalog.requireGroup("authorization");
            assertEquals(List.of(Access.READ, Access.CHANGE), authorization.levels());
            assertTrue(Access.CHANGE.satisfies(Access.READ));
            assertFalse(Access.READ.satisfies(Access.CHANGE));
        }
    }
}
