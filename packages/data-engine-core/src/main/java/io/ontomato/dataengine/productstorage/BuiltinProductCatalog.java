package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.IOException;
import java.util.List;
import java.util.Map;
import java.util.function.Function;
import java.util.stream.Collectors;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Lazy;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Component;

@Component
@Lazy
public class BuiltinProductCatalog {
    public record Item(Kind kind, String id, String name, Boolean template, List<Reference> references,
                       JsonNode definition) {}
    public record Catalog(int schemaVersion, List<Item> items) {}

    private final List<Item> items;
    private final Map<Target, Item> byTarget;

    @Autowired
    public BuiltinProductCatalog(ObjectMapper json) throws IOException {
        this(load(json));
    }

    public BuiltinProductCatalog(Catalog catalog) {
        if (catalog.schemaVersion() != 2)
            throw new IllegalArgumentException("Unsupported builtin product catalog schema: " + catalog.schemaVersion());
        items = List.copyOf(catalog.items());
        byTarget = items.stream().collect(Collectors.toUnmodifiableMap(
                item -> new Target(item.kind(), item.id()), Function.identity()));
    }

    private static Catalog load(ObjectMapper json) throws IOException {
        var resource = new ClassPathResource("/productstorage/builtin-product-catalog.generated.json");
        try (var stream = resource.getInputStream()) {
            return json.readValue(stream, Catalog.class);
        }
    }

    public boolean exists(Kind kind, String id) {
        return byTarget.containsKey(new Target(kind, id));
    }

    public Item get(Kind kind, String id) {
        return byTarget.get(new Target(kind, id));
    }

    public List<Item> list(Kind kind) {
        return items.stream().filter(item -> item.kind() == kind).toList();
    }

    public List<Item> findReferencing(TargetKind targetKind, String targetId) {
        return items.stream().filter(item -> item.references().stream()
                .anyMatch(edge -> edge.targetKind() == targetKind && edge.targetId().equals(targetId))).toList();
    }
}
