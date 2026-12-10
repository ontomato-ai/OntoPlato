package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.Reference;
import java.io.IOException;
import java.util.List;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;

@Component
public class PresetAgentCatalog {
    record Preset(String kind, String name, int sortOrder, String applicationId,
                  JsonNode definition, List<Reference> references) {}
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

    List<Preset> presets() {
        return presets;
    }
}
