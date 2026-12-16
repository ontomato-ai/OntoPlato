package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.ComponentReferences;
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
        for (var item : catalog.items()) {
            validateBuiltinItem(item);
        }
        items = List.copyOf(catalog.items());
        byTarget = items.stream().collect(Collectors.toUnmodifiableMap(
                item -> new Target(item.kind(), item.id()), Function.identity()));
    }

    private static void validateBuiltinItem(Item item) {
        if (item.kind() == Kind.COMPONENT && ComponentReferences.isDomainScopedOrReserved(item.id())) {
            throw new IllegalArgumentException("Built-in catalog cannot declare a domain component: " + item.id());
        }
        if (item.references() != null) {
            for (var edge : item.references()) {
                if (edge.targetKind() == TargetKind.COMPONENT
                        && ComponentReferences.isDomainScopedOrReserved(edge.targetId())) {
                    throw new IllegalArgumentException(
                            "Built-in product definition " + item.id() + " cannot reference domain component: " + edge.targetId());
                }
            }
        }
        var definition = item.definition();
        if (definition == null || !definition.isObject()) return;
        if (item.kind() == Kind.PROJECTION) {
            var componentId = definition.path("componentId");
            if (componentId.isTextual() && ComponentReferences.isDomainScopedOrReserved(componentId.asText())) {
                throw new IllegalArgumentException(
                        "Built-in projection " + item.id() + " cannot bind domain component: " + componentId.asText());
            }
        } else if (item.kind() == Kind.PANEL) {
            var components = definition.path("manifest").path("components");
            if (components.isObject()) {
                for (var entry : components.properties()) {
                    var value = entry.getValue();
                    if (value.isTextual() && ComponentReferences.isDomainScopedOrReserved(value.asText())) {
                        throw new IllegalArgumentException(
                                "Built-in panel " + item.id() + " cannot bind domain component: " + value.asText());
                    }
                }
            }
        }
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
