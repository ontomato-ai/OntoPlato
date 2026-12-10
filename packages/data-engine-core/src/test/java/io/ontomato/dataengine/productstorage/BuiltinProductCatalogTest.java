package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import java.util.List;
import org.junit.jupiter.api.Test;

class BuiltinProductCatalogTest {
    @Test
    void readsVersionedItemsAndMatchesReferencesByKindAndId() throws Exception {
        var json = new ObjectMapper();
        var source = json.readValue("""
                {"schemaVersion":1, "items":[
                  {"kind":"PANEL","id":"builtin-product-panel","name":"Panel","template":false,
                   "references":[{"targetKind":"PROJECTION","targetId":"builtin-product-projection","usage":"member.projection"}]},
                  {"kind":"PROJECTION","id":"builtin-product-projection","name":"Projection",
                   "references":[{"targetKind":"COMPONENT","targetId":"sdk/dashboard","usage":"projection.component"}]}
                ]}
                """, BuiltinProductCatalog.Catalog.class);
        var catalog = new BuiltinProductCatalog(source);
        assertTrue(catalog.exists(Kind.PANEL, "builtin-product-panel"));
        assertFalse(catalog.exists(Kind.PROJECTION, "builtin-product-panel"));
        var panel = catalog.get(Kind.PANEL, "builtin-product-panel");
        assertEquals(List.of(panel), catalog.list(Kind.PANEL));
        assertEquals(List.of(panel), catalog.findReferencing(TargetKind.PROJECTION, "builtin-product-projection"));
        assertTrue(catalog.findReferencing(TargetKind.PANEL, "builtin-product-projection").isEmpty());
        assertThrows(IllegalArgumentException.class,
                () -> new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, source.items())));
    }
}
