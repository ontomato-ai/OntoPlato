package io.ontomato.dataengine.applications;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.util.Set;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;

@Component
public class ApplicationIconCatalog {
    private record Catalog(int schemaVersion, Set<String> icons) {}

    private final Set<String> icons;

    public ApplicationIconCatalog(ObjectMapper json) throws IOException {
        var resource = new ClassPathResource("/productstorage/application-icons.generated.json");
        try (var stream = resource.getInputStream()) {
            var catalog = json.readValue(stream, Catalog.class);
            if (catalog.schemaVersion() != 1)
                throw new IllegalArgumentException("Unsupported application icon catalog schema: " + catalog.schemaVersion());
            icons = Set.copyOf(catalog.icons());
        }
    }

    public boolean contains(String icon) {
        return icons.contains(icon);
    }
}
