package io.ontomato.dataengine.paneloperations;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.SerializationFeature;
import java.io.IOException;
import java.io.InputStreamReader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.PropertyResourceBundle;
import java.util.ResourceBundle;

/** Exports the Java owners' operation declarations and copy for the Workbench package. */
public final class PanelOperationCatalog {
    private static final List<String> LOCALES = List.of("en", "zh-CN", "zh-TW", "ja", "fr", "de", "it", "ar");
    private static final ObjectMapper JSON = new ObjectMapper();

    private PanelOperationCatalog() {}

    /** Selects keys by prefix from a UTF-8 properties bundle, retaining the original keys. */
    public record LabelSource(String bundle, String prefix) {}

    public record Declaration(Map<String, Object> operation, List<LabelSource> labels) {
        public Declaration(Map<String, Object> operation, LabelSource... labels) {
            this(operation, List.of(labels));
        }
    }

    record Catalog(List<Map<String, Object>> operations, Map<String, Map<String, String>> locales) {}

    static Catalog assemble(List<Declaration> declarations) throws IOException {
        var locales = new LinkedHashMap<String, Map<String, String>>();
        LOCALES.forEach(locale -> locales.put(locale, new LinkedHashMap<>()));

        var labelSources = declarations.stream().flatMap(declaration -> declaration.labels().stream()).distinct().toList();
        for (LabelSource source : labelSources) {
            var keys = bundle(source.bundle(), "en").keySet().stream()
                    .filter(key -> key.startsWith(source.prefix())).toList();
            for (String locale : LOCALES) {
                ResourceBundle copy = bundle(source.bundle(), locale);
                for (String key : keys) locales.get(locale).put(key, copy.getString(key));
            }
        }
        return new Catalog(declarations.stream().map(Declaration::operation).toList(), locales);
    }

    private static ResourceBundle bundle(String name, String locale) throws IOException {
        String suffix = "en".equals(locale) ? "" : "_" + locale.replace('-', '_');
        String file = name + suffix + ".properties";
        try (var reader = new InputStreamReader(
                PanelOperationCatalog.class.getResourceAsStream("/" + file), StandardCharsets.UTF_8)) {
            return new PropertyResourceBundle(reader);
        }
    }

    public static void main(String[] args) throws IOException {
        Path target = Path.of(args[1]);
        String content = JSON.writerWithDefaultPrettyPrinter().with(SerializationFeature.ORDER_MAP_ENTRIES_BY_KEYS)
                .writeValueAsString(assemble(PanelOperationOwners.declarations())) + "\n";
        switch (args[0]) {
            case "export" -> Files.writeString(target, content);
            case "check" -> {
                if (!JSON.readTree(Files.readString(target)).equals(JSON.readTree(content))) {
                    throw new IllegalStateException("Stale Workbench operation catalog. Run "
                            + "./mvnw -pl packages/data-engine-core compile exec:java@export-panel-operation-catalog");
                }
            }
            default -> throw new IllegalArgumentException("Unknown catalog command: " + args[0]);
        }
    }
}
