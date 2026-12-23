package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import io.ontomato.dataengine.service.ComponentReferences;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import java.util.List;
import java.util.Optional;
import org.springframework.context.annotation.Lazy;
import org.springframework.stereotype.Component;

/**
 * Authoritative Java-side lookup and coauthor writer for governed product objects
 * ({@code PANEL}, {@code PROJECTION}, {@code COMPONENT}, {@code AGENT}).
 */
@Component
public class GovernedProductOwnership {
    public record ProductOwnershipFacts(
            String id,
            String name,
            String ownerId,
            List<String> directCoauthorIds,
            List<String> effectiveCoauthorIds,
            String ownerAppId,
            boolean builtin,
            boolean readOnly,
            AuthorizationTypes.DefinitionState state) {}

    private final GovernedProductStore store;
    private final BuiltinProductCatalog builtins;
    private final PlatformComponentPackageStore platformPackages;
    private final MarketInstallationStore marketInstallations;

    GovernedProductOwnership(
            GovernedProductStore store,
            @Lazy BuiltinProductCatalog builtins,
            PlatformComponentPackageStore platformPackages,
            MarketInstallationStore marketInstallations) {
        this.store = store;
        this.builtins = builtins;
        this.platformPackages = platformPackages;
        this.marketInstallations = marketInstallations;
    }

    public Optional<ProductOwnershipFacts> find(String domainId, AuthorizationTypes.Kind kind, String id) {
        Kind storageKind = toStorageKind(kind);
        if (storageKind == null) return Optional.empty();
        var builtin = builtins.get(storageKind, id);
        if (builtin != null) {
            return Optional.of(new ProductOwnershipFacts(
                    builtin.id(),
                    builtin.name() == null || builtin.name().isBlank() ? builtin.id() : builtin.name(),
                    null, List.of(), List.of(), null, true, true, AuthorizationTypes.DefinitionState.PUBLISHED));
        }
        if (storageKind == Kind.COMPONENT && ComponentReferences.isPlatformComponent(id)
                && platformPackages.existsComponent(id)) {
            return Optional.of(new ProductOwnershipFacts(id, id, null, List.of(), List.of(), null, true, true, AuthorizationTypes.DefinitionState.PUBLISHED));
        }
        var row = store.find(new Key(domainId, storageKind, id), false, false);
        if (row == null) return Optional.empty();
        boolean readOnly = marketInstallations.isManagedProduct(domainId, storageKind.name(), id);
        String name = row.name() == null || row.name().isBlank() ? row.id() : row.name();
        return Optional.of(new ProductOwnershipFacts(
                row.id(), name, row.ownerId(), row.coauthorIds(), row.effectiveCoauthorIds(),
                row.ownerAppId(), false, readOnly, GovernedProductStorageService.authorizationFacts(row).state()));
    }

    public void updateCoauthors(String domainId, AuthorizationTypes.Kind kind, String id, List<String> coauthorIds) {
        Kind storageKind = toStorageKind(kind);
        if (storageKind == null) throw new IllegalArgumentException("Not a governed product kind: " + kind);
        store.updateCoauthors(new Key(domainId, storageKind, id), coauthorIds);
    }

    public void clearOwnerApp(String domainId, String appId) {
        store.clearOwnerApp(domainId, appId);
    }

    public static Kind toStorageKind(AuthorizationTypes.Kind kind) {
        return switch (kind) {
            case PANEL -> Kind.PANEL;
            case PROJECTION -> Kind.PROJECTION;
            case COMPONENT -> Kind.COMPONENT;
            case AGENT -> Kind.AGENT;
            default -> null;
        };
    }
}
