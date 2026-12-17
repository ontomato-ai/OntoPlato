package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import io.ontomato.dataengine.service.agent.OntologyAgentModelSettings;
import java.io.File;
import java.lang.reflect.Method;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.function.BiFunction;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import java.util.stream.Stream;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * Each shipped language pack supplies its own values and covers the English keys.
 * An unknown language uses the English pack.
 */
class DataEngineLangResourcesTest {

    private static final Path LANG = Path.of("../../packages/data-engine-core/conf-defaults/lang");
    private static final Path OFFLINE_UPGRADE = Path.of("../../packages/agent-runtime/src/offline-upgrade.ts");
    private static final Pattern PLACEHOLDER = Pattern.compile("\\{[^}]+\\}");
    private static final Pattern OFFLINE_SLOT_BLOCK = Pattern.compile(
            "ONTOLOGY_USAGE_SLOT_ROLES[^=]*=\\s*\\[(.*?)\\];", Pattern.DOTALL);
    private static final Pattern SLOT_KIND = Pattern.compile("\\bkind\\s*:\\s*\"([^\"]+)\"");
    private static final Set<String> SHIPPED_LANGUAGES = Set.of("ar", "de", "en", "fr", "it", "ja", "zh-CN", "zh-TW");

    @TempDir
    Path conf;

    @Test
    void languagePacksKeepTheirValuesAndEnglishFallback() throws Exception {
        Files.createDirectories(conf.resolve("lang"));
        try (Stream<Path> files = Files.list(LANG)) {
            for (Path file : files.toList()) {
                Files.copy(file, conf.resolve("lang").resolve(file.getFileName()));
            }
        }
        BiFunction<String, String, String> lang = langService(conf);
        Map<String, String> english = pack(LANG.resolve("en.json"));
        try (Stream<Path> files = Files.list(LANG)) {
            for (Path file : files.filter(p -> !p.getFileName().toString().equals("en.json")).toList()) {
                String name = file.getFileName().toString().replace(".json", "");
                Map<String, String> values = pack(file);
                List<String> missing = english.keySet().stream()
                        .filter(key -> {
                            String value = values.get(key);
                            return value == null || value.isBlank();
                        })
                        .toList();
                assertEquals(List.of(), missing, name + " missing or blank keys");
                english.forEach((key, englishValue) -> assertEquals(
                        placeholders(englishValue),
                        placeholders(values.get(key)),
                        name + " " + key + " placeholders"));
                values.forEach((key, value) -> assertEquals(value, lang.apply(name, key), name + " " + key));
            }
        }
        for (String requested : new String[] { "en", "unknown" }) {
            english.forEach((key, value) -> assertEquals(value, lang.apply(requested, key), requested + " " + key));
        }
    }

    @Test
    void everyCatalogModelTaskHasLocalizedLabelAndHelpInAllEightLanguages() throws Exception {
        Files.createDirectories(conf.resolve("lang"));
        Set<String> present = new LinkedHashSet<>();
        try (Stream<Path> files = Files.list(LANG)) {
            for (Path file : files.filter(path -> path.getFileName().toString().endsWith(".json")).toList()) {
                Files.copy(file, conf.resolve("lang").resolve(file.getFileName()));
                present.add(file.getFileName().toString().replace(".json", ""));
            }
        }
        assertEquals(SHIPPED_LANGUAGES, present, "all eight shipped language packs must exist");
        BiFunction<String, String, String> lang = langService(conf);
        var catalog = OntologyAgentModelSettings.availableAgents();
        assertFalse(catalog.isEmpty(), "model task catalog must not be empty");

        for (String language : SHIPPED_LANGUAGES) {
            Map<String, String> values = pack(LANG.resolve(language + ".json"));
            for (var task : catalog) {
                String labelKey = "panels.modelSettings.usage.tasks." + task.kind() + ".label";
                String helpKey = "panels.modelSettings.usage.tasks." + task.kind() + ".help";
                String label = values.get(labelKey);
                String help = values.get(helpKey);
                assertTrue(label != null && !label.isBlank(), language + " missing " + labelKey);
                assertTrue(help != null && !help.isBlank(), language + " missing " + helpKey);
                assertEquals(label, lang.apply(language, labelKey), language + " resolved " + labelKey);
                assertEquals(help, lang.apply(language, helpKey), language + " resolved " + helpKey);
                assertNotEquals(labelKey, label, language + " must not expose raw key " + labelKey);
                assertNotEquals(helpKey, help, language + " must not expose raw key " + helpKey);
            }
        }
    }

    @Test
    void offlineUpgradeOntologyUsageSlotsStayWithinCurrentCatalog() throws Exception {
        String source = Files.readString(OFFLINE_UPGRADE);
        Matcher block = OFFLINE_SLOT_BLOCK.matcher(source);
        assertTrue(block.find(), "ONTOLOGY_USAGE_SLOT_ROLES must exist in offline-upgrade.ts");
        List<String> upgradeKinds = new ArrayList<>();
        Matcher kindMatcher = SLOT_KIND.matcher(block.group(1));
        while (kindMatcher.find()) {
            upgradeKinds.add(kindMatcher.group(1));
        }
        assertFalse(upgradeKinds.isEmpty(), "offline upgrade must map at least one model usage slot");
        Set<String> catalogKinds = OntologyAgentModelSettings.availableAgents().stream()
                .map(OntologyAgentModelSettings.Agent::kind)
                .collect(Collectors.toSet());
        assertFalse(catalogKinds.contains("action"), "retired action task must not be in catalog");
        assertFalse(upgradeKinds.contains("action"), "retired action task must not be written by 4.1.9 upgrade");
        for (String kind : upgradeKinds) {
            assertTrue(catalogKinds.contains(kind),
                    "4.1.9 offline upgrade slot '" + kind + "' is missing from OntologyAgentModelSettings catalog " + catalogKinds);
        }
    }

    static List<String> placeholders(String message) {
        List<String> found = new ArrayList<>();
        Matcher matcher = PLACEHOLDER.matcher(message);
        while (matcher.find()) {
            found.add(matcher.group());
        }
        Collections.sort(found);
        return found;
    }

    static Map<String, String> pack(Path file) throws Exception {
        Map<String, String> values = new LinkedHashMap<>();
        for (Object entry : JSONArray.parseArray(Files.readString(file))) {
            JSONObject object = (JSONObject) entry;
            values.put(object.getString("key"), object.getString("value"));
        }
        return values;
    }

    /** The production service loaded in its own class loader whose classpath starts with the conf directory. */
    static BiFunction<String, String, String> langService(Path conf) throws Exception {
        List<URL> urls = new ArrayList<>(List.of(conf.toAbsolutePath().toUri().toURL()));
        for (String entry : System.getProperty("java.class.path").split(File.pathSeparator)) {
            urls.add(Path.of(entry).toAbsolutePath().toUri().toURL());
        }
        URLClassLoader loader = new URLClassLoader(urls.toArray(URL[]::new), ClassLoader.getPlatformClassLoader());
        Thread thread = Thread.currentThread();
        ClassLoader previous = thread.getContextClassLoader();
        thread.setContextClassLoader(loader);
        try {
            Class<?> type = loader.loadClass(LangServiceImpl.class.getName());
            Object service = type.getConstructor().newInstance();
            type.getMethod("initService").invoke(service);
            Method get = type.getMethod("get", String.class, String.class);
            return (lang, key) -> {
                try {
                    return (String) get.invoke(service, lang, key);
                } catch (ReflectiveOperationException e) {
                    throw new IllegalStateException(e);
                }
            };
        } finally {
            thread.setContextClassLoader(previous);
        }
    }
}
