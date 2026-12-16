package io.ontomato.dataengine.applications;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.web.util.UriUtils;

/**
 * Single owner rule for creating an independent new application from an existing application.
 *
 * <p>Both application copy (catalogue copy draft) and portable application package import use this
 * single rule to reassign application-scoped identifiers and publication defaults:
 * owned panel IDs, owned projection IDs, entry root and entry paths, domain-unique {@code pageKey}
 * values, frame/delivery references, and private {@code initialOpenEntryIds}.</p>
 */
public final class ApplicationRelocation {
    private ApplicationRelocation() {}

    public record Plan(
            ApplicationController.PanelEntry entry,
            List<ApplicationPanelUse> panelUses,
            List<String> initialOpenEntryIds,
            String framePanelId,
            ApplicationCatalog.Delivery delivery,
            Map<String, String> panelIdMap,
            Map<String, String> projectionIdMap,
            Map<String, String> pathMap,
            Map<String, String> pageKeyMap) {}

    public static Plan relocate(
            String targetAppId,
            String sourceEntryPath,
            List<ApplicationPanelUse> sourceUses,
            String framePanelId,
            ApplicationCatalog.Delivery delivery,
            List<String> ownedPanelIds,
            List<String> ownedProjectionIds) {
        ApplicationCatalog.validateId(targetAppId);
        if (!targetAppId.startsWith("app-")) {
            throw ApplicationCatalog.bad("A domain application requires an app- ID");
        }
        var root = ApplicationCatalog.assignedPanelRoot(targetAppId);

        var panelIdMap = new LinkedHashMap<String, String>();
        if (ownedPanelIds != null) {
            int index = 0;
            for (var panelId : ownedPanelIds) {
                if (panelId == null || panelId.isBlank() || panelIdMap.containsKey(panelId)) {
                    throw ApplicationCatalog.bad("Owned panel IDs must be unique and nonblank");
                }
                panelIdMap.put(panelId, targetAppId + "-panel-" + (++index));
            }
        }

        var projectionIdMap = new LinkedHashMap<String, String>();
        if (ownedProjectionIds != null) {
            int index = 0;
            for (var projectionId : ownedProjectionIds) {
                if (projectionId == null || projectionId.isBlank()
                        || projectionIdMap.containsKey(projectionId)
                        || panelIdMap.containsKey(projectionId)) {
                    throw ApplicationCatalog.bad("Owned projection IDs must be unique and nonblank");
                }
                projectionIdMap.put(projectionId, targetAppId + "-projection-" + (++index));
            }
        }

        var pathMap = new LinkedHashMap<String, String>();
        if (sourceEntryPath != null && !sourceEntryPath.isBlank()) {
            pathMap.put(sourceEntryPath, root);
        }

        var pageKeyMap = new LinkedHashMap<String, String>();
        var relocatedUses = new ArrayList<ApplicationPanelUse>();
        var usedPaths = new HashSet<String>();
        var usedPageKeys = new HashSet<String>();

        if (sourceUses != null) {
            for (var use : sourceUses) {
                if (!ApplicationCatalog.validEntryKey(use.id())) {
                    throw ApplicationRefusals.entryInvalid();
                }
                var suffix = relativeEntrySuffix(use.path(), sourceEntryPath, use.id());
                var candidatePath = ApplicationPanelUse.canonicalPath(suffix.isEmpty() ? root : root + "/" + suffix);
                if (!usedPaths.add(candidatePath)) {
                    var encodedId = UriUtils.encodePathSegment(use.id(), StandardCharsets.UTF_8);
                    candidatePath = ApplicationPanelUse.canonicalPath(root + "/" + encodedId);
                    var attempt = 2;
                    while (!usedPaths.add(candidatePath)) {
                        candidatePath = ApplicationPanelUse.canonicalPath(root + "/" + encodedId + "-" + attempt++);
                    }
                }
                if (use.path() != null && !use.path().isBlank()) {
                    pathMap.put(use.path(), candidatePath);
                }

                var newPageKey = targetAppId + ":" + use.id();
                if (!usedPageKeys.add(newPageKey)) {
                    throw ApplicationRefusals.entryIdDuplicate(use.id());
                }
                if (use.pageKey() != null && !use.pageKey().isBlank()) {
                    pageKeyMap.put(use.pageKey(), newPageKey);
                }

                var newPanelId = use.panelId() != null ? panelIdMap.getOrDefault(use.panelId(), use.panelId()) : null;
                relocatedUses.add(new ApplicationPanelUse(
                        use.id(),
                        newPageKey,
                        newPanelId,
                        candidatePath,
                        use.defaultAgent(),
                        use.names(),
                        use.descriptions(),
                        use.inputs(),
                        use.groupKey(),
                        use.icon(),
                        use.kind(),
                        use.pageComposer(),
                        use.inMenu()));
            }
        }

        var newFramePanelId = framePanelId != null ? panelIdMap.getOrDefault(framePanelId, framePanelId) : null;
        ApplicationCatalog.Delivery newDelivery = null;
        if (delivery != null) {
            var panels = delivery.panels() == null ? List.<String>of()
                    : delivery.panels().stream().map(id -> panelIdMap.getOrDefault(id, id)).toList();
            var projections = delivery.projections() == null ? List.<String>of()
                    : delivery.projections().stream().map(id -> projectionIdMap.getOrDefault(id, id)).toList();
            newDelivery = new ApplicationCatalog.Delivery(
                    panels,
                    projections,
                    delivery.packages() == null ? List.of() : List.copyOf(delivery.packages()),
                    delivery.agents() == null ? List.of() : List.copyOf(delivery.agents()),
                    delivery.skills() == null ? List.of() : List.copyOf(delivery.skills()));
        }

        return new Plan(
                new ApplicationController.PanelEntry(root, "panels"),
                List.copyOf(relocatedUses),
                List.of(),
                newFramePanelId,
                newDelivery,
                Map.copyOf(panelIdMap),
                Map.copyOf(projectionIdMap),
                Map.copyOf(pathMap),
                Map.copyOf(pageKeyMap));
    }

    static String relativeEntrySuffix(String path, String sourceRoot, String fallbackId) {
        if (path == null || path.isBlank()) {
            return UriUtils.encodePathSegment(fallbackId, StandardCharsets.UTF_8);
        }
        String tail = path;
        if (sourceRoot != null && !sourceRoot.isBlank()) {
            var normalizedRoot = sourceRoot.endsWith("/") ? sourceRoot.substring(0, sourceRoot.length() - 1) : sourceRoot;
            if (tail.equals(normalizedRoot)) return "";
            if (tail.startsWith(normalizedRoot + "/")) {
                tail = tail.substring(normalizedRoot.length() + 1);
            } else {
                var namespaceRoot = applicationNamespaceRoot(normalizedRoot);
                if (namespaceRoot != null) {
                    if (tail.equals(namespaceRoot)) return "";
                    if (tail.startsWith(namespaceRoot + "/")) {
                        tail = tail.substring(namespaceRoot.length() + 1);
                    }
                }
            }
        }
        while (tail.startsWith("/")) tail = tail.substring(1);
        while (tail.endsWith("/")) tail = tail.substring(0, tail.length() - 1);
        return tail;
    }

    private static String applicationNamespaceRoot(String normalizedRoot) {
        var prefix = "/applications/";
        if (!normalizedRoot.startsWith(prefix)) return null;
        var rest = normalizedRoot.substring(prefix.length());
        var slash = rest.indexOf('/');
        if (slash <= 0) return null;
        return prefix + rest.substring(0, slash);
    }
}
