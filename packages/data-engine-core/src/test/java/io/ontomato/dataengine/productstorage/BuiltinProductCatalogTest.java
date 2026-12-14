package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.BuiltinProductIds;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.core.io.support.PathMatchingResourcePatternResolver;

class BuiltinProductCatalogTest {
    @Test
    void realCatalogCoversAllBuiltinApplicationPanelsAndFrames() throws Exception {
        var json = new ObjectMapper();
        var catalog = new BuiltinProductCatalog(json);
        assertEquals(63, catalog.list(Kind.PANEL).size());
        assertFalse(catalog.list(Kind.PROJECTION).isEmpty());
        assertFalse(catalog.list(Kind.COMPONENT).isEmpty());
        assertTrue(catalog.exists(Kind.COMPONENT, "@ontomato/sdk:AgentChat"));
        assertTrue(catalog.exists(Kind.COMPONENT, "@ontomato/sdk:ObjectList"));
        for (var kind : Kind.values()) {
            for (var item : catalog.list(kind)) {
                if (kind == Kind.COMPONENT)
                    assertTrue(item.id().startsWith("@ontomato/sdk:"), item::id);
                else
                    assertTrue(BuiltinProductIds.isValid(item.id()), item::id);
            }
        }

        var declarations = new PathMatchingResourcePatternResolver().getResources("classpath*:applications/*.json");
        assertTrue(declarations.length > 0, "Expected bundled application declarations");
        for (var declaration : declarations) {
            try (var stream = declaration.getInputStream()) {
                var application = json.readTree(stream);
                for (var field : List.of("panelId", "framePanelId")) {
                    for (var value : application.findValues(field)) {
                        String id = value.asText();
                        if (id.startsWith(BuiltinProductIds.PREFIX))
                            assertTrue(catalog.exists(Kind.PANEL, id),
                                    () -> declaration.getFilename() + " references missing " + field + " " + id);
                    }
                }
            }
        }
    }

    @Test
    void readsVersionedItemsAndMatchesReferencesByKindAndId() throws Exception {
        var json = new ObjectMapper();
        var source = json.readValue("""
                {"schemaVersion":2, "items":[
                  {"kind":"PANEL","id":"builtin-product-panel","name":"Panel","template":false,
                   "definition":{"manifest":{"state":{},"members":{}}},
                   "references":[{"targetKind":"PROJECTION","targetId":"builtin-product-projection","usage":"member.projection"}]},
                  {"kind":"PROJECTION","id":"builtin-product-projection","name":"Projection",
                   "definition":{"componentId":"sdk/dashboard"},
                   "references":[{"targetKind":"COMPONENT","targetId":"sdk/dashboard","usage":"projection.component"}]}
                ]}
                """, BuiltinProductCatalog.Catalog.class);
        var catalog = new BuiltinProductCatalog(source);
        assertTrue(catalog.exists(Kind.PANEL, "builtin-product-panel"));
        assertFalse(catalog.exists(Kind.PROJECTION, "builtin-product-panel"));
        var panel = catalog.get(Kind.PANEL, "builtin-product-panel");
        assertTrue(panel.definition().required("manifest").isObject());
        assertEquals(List.of(panel), catalog.list(Kind.PANEL));
        assertEquals(List.of(panel), catalog.findReferencing(TargetKind.PROJECTION, "builtin-product-projection"));
        assertTrue(catalog.findReferencing(TargetKind.PANEL, "builtin-product-projection").isEmpty());
        assertThrows(IllegalArgumentException.class,
                () -> new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(1, source.items())));
    }
}
