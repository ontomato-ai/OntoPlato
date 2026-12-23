package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

class CoreAssetProductReferencesTest {
    private final GovernedProductStore store = mock(GovernedProductStore.class);
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final SubjectContext subject = new SubjectContext(
            new VerifiedIdentity("domain", "viewer", CredentialLimit.UNRESTRICTED), null, Map.of(), Set.of(), Set.of());

    @BeforeEach
    void ranges() {
        var use = AuthorizationTypes.Verb.USE;
        grantPanels("granted");
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PROJECTION, Set.of(use)))
                .thenReturn(Map.of(use, new ObjectVisibilityRange("viewer", Set.of(), false)));
    }

    private void grantPanels(String... ids) {
        var use = AuthorizationTypes.Verb.USE;
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PANEL, Set.of(use)))
                .thenReturn(Map.of(use, new ObjectVisibilityRange("viewer", Set.of(ids), false)));
    }

    @Test
    void expandsDirectProjectionsOnlyOnce() {
        grantPanels("granted", "direct");
        var use = AuthorizationTypes.Verb.USE;
        when(authorization.readObjectRanges(subject, AuthorizationTypes.Kind.PROJECTION, Set.of(use)))
                .thenReturn(Map.of(use, new ObjectVisibilityRange("viewer", Set.of("builtin-projection"), false)));
        var direct = row(Kind.PANEL, "direct", "Direct", "viewer");
        referrers(TargetKind.READ_FUNCTION, "fn", direct,
                row(Kind.PROJECTION, "local", "Hidden projection", "other"));
        referrers(TargetKind.PROJECTION, "local", direct, row(Kind.PANEL, "hidden", "Hidden panel", "other"),
                row(Kind.PROJECTION, "nested", "Nested", "viewer"));
        referrers(TargetKind.PROJECTION, "builtin-projection", row(Kind.PANEL, "granted", " ", "other"));
        var component = references(
                item(Kind.PROJECTION, "builtin-projection", "Built-in projection", TargetKind.READ_FUNCTION, "fn"),
                item(Kind.PANEL, "direct", "Built-in twin", TargetKind.PROJECTION, "builtin-projection"));

        var result = component.find(subject, Asset.FUNCTION, List.of("fn"));

        assertEquals(List.of("Direct (direct)", "granted", "Built-in twin (direct)"),
                result.panels().stream().map(CoreAssetProductReferences.Product::label).toList());
        assertEquals(List.of("Built-in projection (builtin-projection)"),
                result.projections().stream().map(CoreAssetProductReferences.Product::label).toList());
        assertEquals(2, result.hiddenCount());
        String message = component.refusal(subject, Asset.FUNCTION, "fn", "en", false);
        assertTrue(message.contains("Cannot delete function"));
        assertTrue(message.contains("2 hidden"));
        assertTrue(message.contains("Clear the panels or projections"));
        assertFalse(message.contains("Hidden"));
        verify(store, never()).referring(new UsedByInput("domain", TargetKind.PROJECTION, "nested", false));
    }

    @Test
    void resolvesObjectDetailPanelsWithoutLeakingHiddenBindings() {
        var local = row(Kind.OBJECT_DETAIL, "Device", "", "viewer",
                new Reference(TargetKind.PANEL, "private-detail", "object-detail.panel"));
        var builtin = row(Kind.OBJECT_DETAIL, "Site", "", "viewer",
                new Reference(TargetKind.PANEL, "builtin-detail", "object-detail.panel"));
        referrers(TargetKind.OBJECT_TYPE, "Device", local);
        referrers(TargetKind.OBJECT_TYPE, "Site", builtin);
        when(store.find(local.key(), false, true)).thenReturn(local);
        when(store.find(builtin.key(), false, true)).thenReturn(builtin);
        when(store.find(new Key("domain", Kind.PANEL, "private-detail"), false, false))
                .thenReturn(row(Kind.PANEL, "private-detail", "Private detail", "other"));
        var component = references(item(Kind.PANEL, "builtin-detail", "Detail", TargetKind.OBJECT_TYPE, "Unrelated"));

        var hidden = component.find(subject, Asset.OBJECT_TYPE, List.of("Device", "Site"));
        assertTrue(hidden.objectDetails().isEmpty());
        assertEquals(2, hidden.hiddenCount());

        grantPanels("builtin-detail");
        var result = component.find(subject, Asset.OBJECT_TYPE, List.of("Device", "Site"));

        assertEquals(List.of("Detail (builtin-detail)"),
                result.objectDetails().stream().map(CoreAssetProductReferences.Product::label).toList());
        assertEquals(1, result.hiddenCount());
        assertTrue(result.present());
        String message = component.guidance(result, "en");
        assertTrue(message.contains("Clear Object Detail Configuration"));
        assertFalse(message.contains("private-detail"));
        assertFalse(message.contains("panels or projections"));
    }

    @Test
    void cleanupUsesSameDomainWithoutReadingPermissions() {
        var component = references(item(Kind.PANEL, "builtin", "Builtin", TargetKind.ACTION, "action"));
        when(store.hasCoreAssetReferrer("domain", TargetKind.READ_FUNCTION, "fn")).thenReturn(true);
        when(store.hasCoreAssetReferrer("domain", TargetKind.METRIC, "metric")).thenReturn(true);
        when(store.hasCoreAssetReferrer("domain", TargetKind.INTERFACE, "Facility")).thenReturn(true);

        assertTrue(component.isReferenced("domain", Asset.FUNCTION, "fn"));
        assertFalse(component.isReferenced("other-domain", Asset.FUNCTION, "fn"));
        assertTrue(component.isReferenced("domain", Asset.ACTION, "action"));
        assertTrue(component.isReferenced("domain", Asset.METRIC_VIEW, "metric"));
        assertTrue(component.isReferenced("domain", Asset.INTERFACE, "Facility"));
        verify(store).hasCoreAssetReferrer("domain", TargetKind.READ_FUNCTION, "fn");
        verifyNoInteractions(authorization);
    }

    private CoreAssetProductReferences references(BuiltinProductCatalog.Item... entries) {
        return new CoreAssetProductReferences(store, new BuiltinProductCatalog(new BuiltinProductCatalog.Catalog(2, List.of(entries))),
                authorization, mock(CapabilityDefinitions.class), (lang, key) -> switch (key) {
                    case "CoreAssetReferences.functionDelete" -> "Cannot delete function.";
                    case "CoreAssetReferences.hidden" -> "{count} hidden.";
                    case "CoreAssetReferences.clearProducts" -> "Clear the panels or projections.";
                    case "CoreAssetReferences.clearObjectDetails" -> "Clear Object Detail Configuration.";
                    case "CoreAssetReferences.panels", "CoreAssetReferences.projections", "CoreAssetReferences.objectDetails" -> "{names}";
                    default -> key;
                });
    }

    private void referrers(TargetKind kind, String id, StoredRecord... rows) {
        when(store.referring(new UsedByInput("domain", kind, id, false))).thenReturn(List.of(rows));
    }

    private static StoredRecord row(Kind kind, String id, String name, String owner, Reference... edges) {
        return new StoredRecord("domain", kind, id, owner, name, "published", 1, "1", null, null, null, List.of(edges));
    }

    private static BuiltinProductCatalog.Item item(Kind kind, String id, String name, TargetKind target, String targetId) {
        return new BuiltinProductCatalog.Item(kind, id, name, false, List.of(new Reference(target, targetId, "test")), null);
    }
}
