package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Reference;
import java.io.IOException;
import java.util.List;
import java.util.Optional;
import java.util.Set;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;

@Component
public class PresetAgentCatalog {
    public record Preset(String id, String kind, String name, int sortOrder, String applicationId,
                         List<JsonNode> builtInSkills, Set<String> supportedCallbacks,
                         JsonNode definition, List<Reference> references) {
        public Preset {
            builtInSkills = builtInSkills == null ? List.of() : List.copyOf(builtInSkills);
            supportedCallbacks = supportedCallbacks == null ? Set.of() : Set.copyOf(supportedCallbacks);
            references = references == null ? List.of() : List.copyOf(references);
        }

        public Preset(String id, String kind, String name, int sortOrder, String applicationId,
                      List<JsonNode> builtInSkills, JsonNode definition, List<Reference> references) {
            this(id, kind, name, sortOrder, applicationId, builtInSkills, Set.of(), definition, references);
        }

        public Preset(String kind, String name, int sortOrder, String applicationId,
                      JsonNode definition, List<Reference> references) {
            this(null, kind, name, sortOrder, applicationId, List.of(), Set.of(), definition, references);
        }

        public String defaultName() {
            String value = definition == null ? null : definition.path("name").asText(null);
            return value != null && !value.isBlank() ? value : name;
        }

        public String defaultDescription() {
            return definition == null ? "" : definition.path("description").asText("");
        }
    }

    private record Catalog(int schemaVersion, List<Preset> presets) {}

    private final List<Preset> presets;

    public PresetAgentCatalog(ObjectMapper json) throws IOException {
        var resource = new ClassPathResource("/productstorage/preset-agents.generated.json");
        try (var stream = resource.getInputStream()) {
            var catalog = json.readValue(stream, Catalog.class);
            if (catalog.schemaVersion() != 1)
                throw new IllegalArgumentException("Unsupported preset agent catalog schema: " + catalog.schemaVersion());
            presets = List.copyOf(catalog.presets());
        }
    }

    public List<Preset> presets() {
        return presets;
    }

    public Optional<Preset> findByKind(String kind) {
        return presets.stream().filter(preset -> preset.kind().equals(kind)).findFirst();
    }
}
