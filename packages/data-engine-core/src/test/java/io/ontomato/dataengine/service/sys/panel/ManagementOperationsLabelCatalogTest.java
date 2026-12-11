package io.ontomato.dataengine.service.sys.panel;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.StringReader;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Locale;
import java.util.Properties;
import java.util.PropertyResourceBundle;
import java.util.ResourceBundle;
import java.util.Set;
import java.util.stream.Collectors;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.beans.BeanUtils;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;
import org.springframework.context.annotation.ClassPathBeanDefinitionScanner;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.type.filter.AssignableTypeFilter;

class ManagementOperationsLabelCatalogTest {
    private static final String OPERATION_KEY_PREFIX = "policy.op.";
    private static final String GROUP_KEY_PREFIX = "policy.opGroup.";
    private static final String GROUP_DESC_KEY_PREFIX = "policy.opGroupDesc.";
    private static final AnnotationConfigApplicationContext CONTEXT = new AnnotationConfigApplicationContext();
    private static Set<String> publicOperationIds;

    @BeforeAll
    static void registerContributors() {
        var scanner = new ClassPathBeanDefinitionScanner(CONTEXT, false);
        scanner.addIncludeFilter(new AssignableTypeFilter(ManagementOperations.Contributor.class));
        scanner.scan("io.ontomato.dataengine");
        CONTEXT.registerBean(ObjectMapper.class, () -> new ObjectMapper());
        CONTEXT.registerBean(ManagementRequestAccess.class, () -> mock(ManagementRequestAccess.class));
        CONTEXT.registerBean(AuthorizationService.class, () -> mock(AuthorizationService.class));
        CONTEXT.register(ManagementOperations.class);
        CONTEXT.refresh();

        var publicCodeSource = ManagementOperations.class.getProtectionDomain().getCodeSource();
        publicOperationIds = CONTEXT.getBeansOfType(ManagementOperations.Contributor.class).values().stream()
                .filter(contributor -> publicCodeSource.equals(contributor.getClass().getProtectionDomain().getCodeSource()))
                .flatMap(contributor -> contributor.managementOperations().stream())
                .map(ManagementOperations.Operation::id)
                .collect(Collectors.toSet());
    }

    @AfterAll
    static void closeContext() {
        CONTEXT.close();
    }

    @ParameterizedTest
    @ValueSource(strings = {"en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar"})
    void suppliesAndRendersEveryOperationAndGroupIn(String language) throws IOException {
        String suffix = "en".equals(language) ? "" : "_" + language.replace('-', '_');
        var resource = new ClassPathResource("governance_panel" + suffix + ".properties");
        var labels = new Properties();
        try (var reader = new InputStreamReader(resource.getInputStream(), StandardCharsets.UTF_8)) {
            labels.load(reader);
        }

        var catalog = CONTEXT.getBean(ManagementOperations.class);
        var operations = catalog.list();
        var groups = catalog.groups();
        var copy = GovernancePanelCopy.of(language);
        var renderedGroups = operationCatalog(catalog, copy).groups();
        assertEquals(groups.size(), renderedGroups.size());
        for (int index = 0; index < groups.size(); index++) {
            var group = groups.get(index);
            var rendered = renderedGroups.get(index);
            assertEquals(group.groupId(), rendered.id());
            assertEquals(requiredLabel(labels, GROUP_KEY_PREFIX + group.groupId()), rendered.label());
            assertEquals(labels.getProperty(GROUP_DESC_KEY_PREFIX + group.groupId()), rendered.description());
            assertEquals(group.operations().size(), rendered.operations().size());
            for (int opIndex = 0; opIndex < group.operations().size(); opIndex++) {
                var operation = group.operations().get(opIndex);
                var item = rendered.operations().get(opIndex);
                assertEquals(operation.id(), item.id());
                assertEquals(requiredLabel(labels, OPERATION_KEY_PREFIX + operation.id()), item.label());
                assertEquals(operation.access(), item.access());
            }
        }

        var declaredIds = labels.stringPropertyNames().stream()
                .filter(key -> key.startsWith(OPERATION_KEY_PREFIX))
                .map(key -> key.substring(OPERATION_KEY_PREFIX.length()))
                .collect(Collectors.toSet());
        var registeredIds = operations.stream().map(ManagementOperations.Operation::id).collect(Collectors.toSet());
        assertEquals(registeredIds, declaredIds);

        var declaredGroups = labels.stringPropertyNames().stream()
                .filter(key -> key.startsWith(GROUP_KEY_PREFIX))
                .map(key -> key.substring(GROUP_KEY_PREFIX.length()))
                .collect(Collectors.toSet());
        var registeredGroups = operations.stream().map(ManagementOperations.Operation::group).collect(Collectors.toSet());
        assertEquals(registeredGroups, declaredGroups);

        var declaredDescriptions = labels.stringPropertyNames().stream()
                .filter(key -> key.startsWith(GROUP_DESC_KEY_PREFIX))
                .map(key -> key.substring(GROUP_DESC_KEY_PREFIX.length()))
                .collect(Collectors.toSet());
        assertTrue(registeredGroups.containsAll(declaredDescriptions), "Unknown group in descriptions: " + declaredDescriptions);
    }

    @Test
    void publicOperationsFallBackToTheirRegisteredEnglishNames() throws ReflectiveOperationException, IOException {
        var bundle = new PropertyResourceBundle(new StringReader("""
                policy.access.read=Read
                policy.access.change=Change
                policy.access.readAndChange=Read, Change
                policy.management.groupOpCount={count} operations
                """));
        var constructor = GovernancePanelCopy.class.getDeclaredConstructor(Locale.class, ResourceBundle.class);
        var copy = BeanUtils.instantiateClass(constructor, Locale.ENGLISH, bundle);
        var catalog = CONTEXT.getBean(ManagementOperations.class);
        var groups = catalog.groups();
        var operations = catalog.list().stream()
                .filter(operation -> publicOperationIds.contains(operation.id()))
                .toList();
        assertFalse(operations.isEmpty(), "Public management operation catalog is empty");

        var renderedNames = operationCatalog(catalog, copy).groups().stream()
                .flatMap(group -> group.operations().stream()).collect(Collectors.toMap(
                        AuthorizationPolicies.ManagementOperationItem::id, AuthorizationPolicies.ManagementOperationItem::label));
        for (var operation : operations) {
            assertTrue(operation.name().matches("[ -~]*[A-Za-z][ -~]*"),
                    operation.id() + " must have an English fallback name");
            assertEquals(operation.name(), renderedNames.get(operation.id()), operation.id());
        }
    }

    private static AuthorizationPolicies.ManagementOperationCatalog operationCatalog(
            ManagementOperations operations, GovernancePanelCopy copy) {
        var owner = new AuthorizationPolicies(null, operations, null, null, null, null, null, null);
        org.springframework.test.util.ReflectionTestUtils.setField(owner, "mappings",
                mock(org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping.class));
        return owner.managementOperationCatalog(copy);
    }

    private static String requiredLabel(Properties labels, String key) {
        String label = labels.getProperty(key, "");
        assertFalse(label.isBlank(), "Missing or blank label: " + key);
        return label;
    }
}
