package io.ontomato.dataengine.service.sys.panel;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.Properties;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;

class GovernanceOperationCopyTest {
    private static final Pattern PARAMETER = Pattern.compile("\\{\\w+}");

    @ParameterizedTest
    @ValueSource(strings = {"en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it"})
    void operationCopyIsPresentInEachLocaleAndKeepsItsParameters(String language) throws IOException {
        var english = operationCopy("en");
        var translations = operationCopy(language);
        assertFalse(english.isEmpty());
        assertEquals(english.keySet(), translations.keySet(), language);
        english.forEach((key, value) -> {
            assertFalse(translations.get(key).isBlank(), key);
            assertEquals(parameters(value), parameters(translations.get(key)), key);
        });
    }

    @ParameterizedTest
    @ValueSource(strings = {"en", "zh-CN", "zh-TW", "ja", "ar", "fr", "de", "it"})
    void attributeDeleteCompletionInterpolatesTheAttributeName(String language) {
        var copy = GovernancePanelCopy.of(language);
        String name = "team_code";
        String message = copy.format("panels.governance.permissionAttribute.deleted", Map.of("name", name));
        assertTrue(message.contains(name));
        assertFalse(message.contains("{name}"));
    }

    private static Map<String, String> operationCopy(String language) throws IOException {
        String suffix = language.equals("en") ? "" : "_" + language.replace('-', '_');
        var properties = new Properties();
        try (var reader = new InputStreamReader(GovernanceOperationCopyTest.class.getResourceAsStream(
                "/governance_panel" + suffix + ".properties"), StandardCharsets.UTF_8)) {
            properties.load(reader);
        }
        return properties.stringPropertyNames().stream()
                .filter(key -> key.startsWith("panels.governance.") || key.startsWith("panels.confirmation."))
                .collect(Collectors.toMap(key -> key, properties::getProperty));
    }

    private static List<String> parameters(String value) {
        return PARAMETER.matcher(value).results().map(match -> match.group()).sorted().toList();
    }
}
