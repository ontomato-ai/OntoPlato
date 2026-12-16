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

    @Test
    void rejectsBuiltinDefinitionsBindingDomainPrivateComponents() throws Exception {
        var json = new ObjectMapper();
        for (String domainId : List.of("domain-component:1", "domain-package:charts:Pie", "domain-package:@acme/charts:Pie")) {
            var builtinComponent = new BuiltinProductCatalog.Catalog(2, List.of(
                    new BuiltinProductCatalog.Item(Kind.COMPONENT, domainId, "Bad", null, List.of(), null)));
            assertThrows(IllegalArgumentException.class, () -> new BuiltinProductCatalog(builtinComponent));

            var builtinProjectionByDef = new BuiltinProductCatalog.Catalog(2, List.of(
                    new BuiltinProductCatalog.Item(Kind.PROJECTION, "builtin-product-proj", "Proj", null, List.of(),
                            json.readTree("{\"componentId\":\"" + domainId + "\"}"))));
            assertThrows(IllegalArgumentException.class, () -> new BuiltinProductCatalog(builtinProjectionByDef));

            var builtinProjectionByRef = new BuiltinProductCatalog.Catalog(2, List.of(
                    new BuiltinProductCatalog.Item(Kind.PROJECTION, "builtin-product-proj", "Proj", null,
                            List.of(new Reference(TargetKind.COMPONENT, domainId, "projection.component")), null)));
            assertThrows(IllegalArgumentException.class, () -> new BuiltinProductCatalog(builtinProjectionByRef));

            var builtinPanelBySlot = new BuiltinProductCatalog.Catalog(2, List.of(
                    new BuiltinProductCatalog.Item(Kind.PANEL, "builtin-product-panel", "Panel", false, List.of(),
                            json.readTree("{\"manifest\":{\"components\":{\"pill\":\"" + domainId + "\"}}}"))));
            assertThrows(IllegalArgumentException.class, () -> new BuiltinProductCatalog(builtinPanelBySlot));
        }
    }
}
