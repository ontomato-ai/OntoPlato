package io.ontomato.dataengine.productstorage;

import static io.ontomato.dataengine.productstorage.ProductStorageTypes.*;

import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ObjectVisibilityRange;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.core.bean.User;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;
import org.springframework.context.annotation.Lazy;
import org.springframework.stereotype.Service;

@Service
public class CoreAssetProductReferences {
    public enum Asset {
        ACTION("action", TargetKind.ACTION),
        METRIC_VIEW("metricView", TargetKind.METRIC),
        FUNCTION("function", TargetKind.READ_FUNCTION, TargetKind.WRITE_FUNCTION),
        OBJECT_TYPE("objectType", TargetKind.OBJECT_TYPE);

        private final String key;
        private final List<TargetKind> targets;

        Asset(String key, TargetKind... targets) {
            this.key = key;
            this.targets = List.of(targets);
        }
    }

    public record Product(String id, String name, boolean builtin) {
        public String label() {
            return name == null || name.isBlank() ? id : name + " (" + id + ")";
        }
    }

    public record References(List<Product> panels, List<Product> projections, List<Product> objectDetails,
            int hiddenCount, boolean hasPanelsOrProjections, boolean hasObjectDetails) {
        public static final References EMPTY = new References(List.of(), List.of(), List.of(), 0, false, false);

        public boolean present() {
            return hasPanelsOrProjections || hasObjectDetails;
        }

        public Map<String, Object> details() {
            return Map.of("panels", panels, "projections", projections, "objectDetails", objectDetails,
                    "hiddenCount", hiddenCount);
        }
    }

    private record SourceKey(boolean builtin, String id) {}

    private record Source(Kind kind, Product product, String ownerId) {
        boolean visible(ObjectVisibilityRange range) {
            return product.builtin() || range.all() || range.objectIds().contains(product.id())
                    || ownerId.equals(range.authorId());
        }

        static Source stored(StoredRecord row) {
            return new Source(row.kind(), new Product(row.id(), row.name(), false), row.ownerId());
        }

        static Source builtin(BuiltinProductCatalog.Item item) {
            return new Source(item.kind(), new Product(item.id(), item.name(), true), null);
        }
    }

    private final GovernedProductStore store;
    private final BuiltinProductCatalog builtins;
    private final AuthorizationService authorization;
    private final CapabilityDefinitions definitions;
    private final LangService lang;

    CoreAssetProductReferences(GovernedProductStore store, @Lazy BuiltinProductCatalog builtins,
            AuthorizationService authorization, CapabilityDefinitions definitions, LangService lang) {
        this.store = store;
        this.builtins = builtins;
        this.authorization = authorization;
        this.definitions = definitions;
        this.lang = lang;
    }

    public boolean isReferenced(String domainId, Asset asset, String id) {
        return asset.targets.stream().anyMatch(kind -> store.hasCoreAssetReferrer(domainId, kind, id)
                || builtins.findReferencing(kind, id).stream().anyMatch(item -> isProduct(item.kind())));
    }

    public References find(User user, Asset asset, String id) {
        return find(definitions.subject(user), asset, List.of(id));
    }

    public References find(SubjectContext subject, Asset asset, List<String> ids) {
        String domain = subject.identity().domainId();
        var panels = new LinkedHashMap<SourceKey, Source>();
        var projections = new LinkedHashMap<SourceKey, Source>();
        var mappings = new LinkedHashSet<String>();
        for (String id : ids) {
            for (TargetKind kind : asset.targets) {
                for (Source source : referring(domain, kind, id)) {
                    switch (source.kind()) {
                        case PANEL -> add(panels, source);
                        case PROJECTION -> add(projections, source);
                        case OBJECT_DETAIL -> {
                            if (asset == Asset.OBJECT_TYPE) mappings.add(source.product().id());
                        }
                        default -> { }
                    }
                }
            }
        }
        for (String projectionId : projections.values().stream().map(source -> source.product().id()).distinct().toList()) {
            referring(domain, TargetKind.PROJECTION, projectionId).stream()
                    .filter(source -> source.kind() == Kind.PANEL).forEach(source -> add(panels, source));
        }
        if (panels.isEmpty() && projections.isEmpty() && mappings.isEmpty()) return References.EMPTY;

        var panelRange = range(subject, AuthorizationTypes.Kind.PANEL);
        var projectionRange = range(subject, AuthorizationTypes.Kind.PROJECTION);
        var visiblePanels = visible(panels, panelRange);
        var visibleProjections = visible(projections, projectionRange);
        var visibleDetails = new LinkedHashMap<SourceKey, Source>();
        int hidden = panels.size() - visiblePanels.size() + projections.size() - visibleProjections.size();
        for (String className : mappings) {
            var mapping = store.find(new Key(domain, Kind.OBJECT_DETAIL, className), false, true);
            if (mapping == null) continue;
            for (Reference edge : mapping.references()) {
                if (edge.targetKind() != TargetKind.PANEL) continue;
                var panel = detailPanel(domain, edge.targetId());
                if (panel != null) {
                    if (panel.visible(panelRange)) add(visibleDetails, panel);
                    else hidden++;
                }
            }
        }
        return new References(visiblePanels, visibleProjections,
                visibleDetails.values().stream().map(Source::product).toList(), hidden,
                !panels.isEmpty() || !projections.isEmpty(), !mappings.isEmpty());
    }

    public String refusal(SubjectContext subject, Asset asset, String id, String language, boolean offline) {
        var references = find(subject, asset, List.of(id));
        return references.present() ? refusal(references, asset, language, offline) : null;
    }

    public String refusal(References references, Asset asset, String language, boolean offline) {
        return lang.get(language, "CoreAssetReferences." + asset.key + (offline ? "Offline" : "Delete"))
                + " " + guidance(references, language);
    }

    public String guidance(References references, String language) {
        var parts = new ArrayList<String>();
        addLabels(parts, "panels", references.panels(), language);
        addLabels(parts, "projections", references.projections(), language);
        addLabels(parts, "objectDetails", references.objectDetails(), language);
        if (references.hiddenCount() > 0) {
            parts.add(lang.get(language, "CoreAssetReferences.hidden")
                    .replace("{count}", Integer.toString(references.hiddenCount())));
        }
        if (references.hasPanelsOrProjections()) parts.add(lang.get(language, "CoreAssetReferences.clearProducts"));
        if (references.hasObjectDetails()) parts.add(lang.get(language, "CoreAssetReferences.clearObjectDetails"));
        return String.join(" ", parts);
    }

    public String detailLabel(Product panel, String language) {
        return lang.get(language, "CoreAssetReferences.objectDetailLabel").replace("{panel}", panel.label());
    }

    private void addLabels(List<String> parts, String key, List<Product> products, String language) {
        if (!products.isEmpty()) {
            parts.add(lang.get(language, "CoreAssetReferences." + key).replace("{names}",
                    products.stream().map(Product::label).collect(Collectors.joining(", "))));
        }
    }

    private List<Source> referring(String domain, TargetKind kind, String id) {
        var sources = new ArrayList<Source>();
        store.referring(new UsedByInput(domain, kind, id, false))
                .forEach(row -> sources.add(Source.stored(row)));
        builtins.findReferencing(kind, id).stream().filter(item -> isProduct(item.kind()))
                .forEach(item -> sources.add(Source.builtin(item)));
        return sources;
    }

    private Source detailPanel(String domain, String id) {
        var row = store.find(new Key(domain, Kind.PANEL, id), false, false);
        if (row != null) return Source.stored(row);
        var item = builtins.get(Kind.PANEL, id);
        return item == null ? null : Source.builtin(item);
    }

    private ObjectVisibilityRange range(SubjectContext subject, AuthorizationTypes.Kind kind) {
        return authorization.readObjectRanges(subject, kind, Set.of(AuthorizationTypes.Verb.USE))
                .get(AuthorizationTypes.Verb.USE);
    }

    private static boolean isProduct(Kind kind) {
        return kind == Kind.PANEL || kind == Kind.PROJECTION;
    }

    private static void add(Map<SourceKey, Source> sources, Source source) {
        sources.putIfAbsent(new SourceKey(source.product().builtin(), source.product().id()), source);
    }

    private static List<Product> visible(Map<SourceKey, Source> sources, ObjectVisibilityRange range) {
        return sources.values().stream().filter(source -> source.visible(range)).map(Source::product).toList();
    }
}
