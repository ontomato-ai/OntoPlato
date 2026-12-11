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
 * Each shipped language pack supplies its own values and covers the English keys.
 * An unknown language uses the English pack.
 */
class DataEngineLangResourcesTest {

    private static final Path LANG = Path.of("../../packages/data-engine-core/conf-defaults/lang");
    private static final Pattern PLACEHOLDER = Pattern.compile("\\{[^}]+\\}");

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

        // Guard L37 (missing table/view guidance) and L38 (business data policy permission guidance) across zh-CN and en.
        assertEquals(
                "数据源中尚不存在该对象类型对应的物理表或视图。请在数据源中创建物理表，或将该对象类型绑定到已有的表或视图。",
                lang.apply("zh-CN", "panels.objectDetail.classTableNotFound"));
        assertEquals(
                "The physical table or view for this object type does not exist in the data source yet. Create the physical table in the data source, or bind this object type to an existing table or view.",
                lang.apply("en", "panels.objectDetail.classTableNotFound"));
        String expectedZhPermission = "你还没有这个对象类型的业务数据权限，请联系管理员在业务数据策略中授权。";
        String expectedEnPermission = "You do not have business data permission for this object type. Please contact an administrator to grant access in a business data policy.";
        assertEquals(expectedZhPermission, lang.apply("zh-CN", "Data.dataPermission.noPermission"));
        assertEquals(expectedEnPermission, lang.apply("en", "Data.dataPermission.noPermission"));
        assertEquals(expectedZhPermission, lang.apply("zh-CN", "panels.objectDetail.classForbidden"));
        assertEquals(expectedEnPermission, lang.apply("en", "panels.objectDetail.classForbidden"));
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
