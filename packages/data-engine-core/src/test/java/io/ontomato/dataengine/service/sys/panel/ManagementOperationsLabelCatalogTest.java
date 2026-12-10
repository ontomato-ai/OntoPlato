package io.ontomato.dataengine.service.sys.panel;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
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

        var operations = CONTEXT.getBean(ManagementOperations.class).list();
        var options = PermissionPolicyObjectForm.managementOperationOptions(operations, GovernancePanelCopy.of(language));
        assertEquals(operations.size(), options.size());
        for (int index = 0; index < operations.size(); index++) {
            var operation = operations.get(index);
            String name = requiredLabel(labels, OPERATION_KEY_PREFIX + operation.id());
            String group = requiredLabel(labels, GROUP_KEY_PREFIX + operation.group());
            var option = options.getJSONObject(index);
            assertEquals(operation.id(), option.getString("value"));
            assertNotEquals(operation.id(), option.getString("label"));
            assertEquals(name, option.getString("label"), operation.id());
            assertEquals(List.of(group), option.getList("groupPath", String.class), operation.id());
            if ("zh-CN".equals(language) && !publicOperationIds.contains(operation.id())) {
                assertEquals(operation.name(), name, operation.id());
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
    }

    @Test
    void publicOperationsFallBackToTheirRegisteredEnglishNames() throws ReflectiveOperationException, IOException {
        var bundle = new PropertyResourceBundle(new StringReader("""
                policy.access.read=Read
                policy.access.change=Change
                """));
        var constructor = GovernancePanelCopy.class.getDeclaredConstructor(Locale.class, ResourceBundle.class);
        var copy = BeanUtils.instantiateClass(constructor, Locale.ENGLISH, bundle);
        var operations = CONTEXT.getBean(ManagementOperations.class).list().stream()
                .filter(operation -> publicOperationIds.contains(operation.id()))
                .toList();
        assertFalse(operations.isEmpty(), "Public management operation catalog is empty");

        var options = PermissionPolicyObjectForm.managementOperationOptions(operations, copy);
        for (int index = 0; index < operations.size(); index++) {
            var operation = operations.get(index);
            assertTrue(operation.name().matches("[ -~]*[A-Za-z][ -~]*"),
                    operation.id() + " must have an English fallback name");
            assertEquals(operation.name(), options.getJSONObject(index).getString("label"), operation.id());
        }
    }

    private static String requiredLabel(Properties labels, String key) {
        String label = labels.getProperty(key, "");
        assertFalse(label.isBlank(), "Missing or blank label: " + key);
        return label;
    }
}
