package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.io.File;
import java.lang.reflect.Method;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.BiFunction;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Stream;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * The enterprise payload's lang directory is the public English pack overlaid with the private packs,
 * as the image staging copies them: every private pack answers with its own values, English comes from
 * the public pack, and an unknown language reads English. Each private pack carries every public key.
 */
class EnterpriseLangResourcesTest {

    private static final Path PUBLIC_LANG = Path.of("../../../ontomato/packages/data-engine-core/conf-defaults/lang");
    private static final Path PRIVATE_LANG = Path.of("../../packages/data-engine-enterprise/conf-defaults/lang");
    private static final Pattern PLACEHOLDER = Pattern.compile("\\{[^}]+\\}");

    @TempDir
    Path conf;

    @Test
    void privatePacksKeepTheirValuesOverThePublicEnglishPack() throws Exception {
        Files.createDirectories(conf.resolve("lang"));
        for (Path dir : List.of(PUBLIC_LANG, PRIVATE_LANG)) {
            try (Stream<Path> files = Files.list(dir)) {
                for (Path file : files.toList()) {
                    Files.copy(file, conf.resolve("lang").resolve(file.getFileName()));
                }
            }
        }
        BiFunction<String, String, String> lang = langService(conf);
        Map<String, String> english = pack(PUBLIC_LANG.resolve("en.json"));
        try (Stream<Path> files = Files.list(PRIVATE_LANG)) {
            for (Path file : files.toList()) {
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
