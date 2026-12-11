package io.ontomato.dataengine.applications;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.util.Map;
import java.util.Set;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;

@Component
public class ApplicationIconCatalog {
    private final Set<String> icons;

    public ApplicationIconCatalog(ObjectMapper json) throws IOException {
        var resource = new ClassPathResource("/ontology-contracts/application-icons.json");
        try (var stream = resource.getInputStream()) {
            var scopes = json.readValue(stream, new TypeReference<Map<String, String>>() {});
            icons = Set.copyOf(scopes.keySet());
        }
    }

    public boolean contains(String icon) {
        return icons.contains(icon);
    }
}
