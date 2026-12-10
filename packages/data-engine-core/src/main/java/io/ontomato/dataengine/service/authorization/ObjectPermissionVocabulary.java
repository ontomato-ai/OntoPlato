package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import java.util.ArrayList;
import java.util.Collection;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Single owner vocabulary for object permission kinds, grantable tiers, read-time ladder expansion,
 * execution scopes, and localized labels across the authorization system.
 */
public final class ObjectPermissionVocabulary {
    private ObjectPermissionVocabulary() {}

    public record KindSpec(
            Kind kind,
            List<Verb> ladder,
            boolean action,
            boolean supportsDomainWide,
            boolean creatable) {
        public Set<Verb> instanceVerbs() {
            return action ? Set.of(Verb.EXECUTE, Verb.EDIT) : Set.copyOf(ladder);
        }

        public Verb defaultGrantVerb() {
            return action ? Verb.EXECUTE : ladder.getFirst();
        }

        public Verb highestAuthorVerb() {
            return action ? Verb.EDIT : ladder.getLast();
        }
    }

    public record LevelOption(String id, String label) {}
    public record ScopeOption(String id, String label) {}
    public record KindDescriptor(
            String kind,
            String label,
            List<LevelOption> levels,
            boolean action,
            boolean supportsDomainWide,
            boolean creatable) {}

    public record VocabularyView(
            List<KindDescriptor> kinds,
            Map<String, String> kindLabels,
            Map<String, String> verbLabels,
            List<ScopeOption> scopes,
            Map<String, String> scopeLabels,
            Map<String, String> categories,
            Map<String, String> sources,
            Map<String, String> labels) {}

    private static final List<KindSpec> OBJECT_SPECS = List.of(
            new KindSpec(Kind.PANEL, List.of(Verb.USE, Verb.EDIT), false, true, true),
            new KindSpec(Kind.PROJECTION, List.of(Verb.USE, Verb.EDIT), false, true, true),
            new KindSpec(Kind.COMPONENT, List.of(Verb.USE, Verb.EDIT), false, true, true),
            new KindSpec(Kind.AGENT, List.of(Verb.USE, Verb.VIEW, Verb.EDIT), false, true, true),
            new KindSpec(Kind.METRIC, List.of(Verb.USE, Verb.EDIT), false, true, true),
            new KindSpec(Kind.READ_FUNCTION, List.of(Verb.USE, Verb.EDIT), false, true, true),
            new KindSpec(Kind.TRIGGER, List.of(Verb.USE, Verb.EDIT), false, true, true),
            new KindSpec(Kind.ACTION, List.of(), true, true, true),
            new KindSpec(Kind.WORKFLOW, List.of(Verb.EDIT), false, false, true),
            new KindSpec(Kind.WRITE_FUNCTION, List.of(Verb.EDIT), false, false, true),
            new KindSpec(Kind.APPLICATION, List.of(Verb.EDIT), false, false, true));

    private static final Map<Kind, KindSpec> SPEC_BY_KIND = indexSpecs();

    private static final List<GrantScope.Kind> SCOPE_ORDER = List.of(
            GrantScope.Kind.all,
            GrantScope.Kind.initiated_by_self,
            GrantScope.Kind.assigned_to_self,
            GrantScope.Kind.self_organization,
            GrantScope.Kind.self_subtree,
            GrantScope.Kind.self_descendants);

    private static Map<Kind, KindSpec> indexSpecs() {
        var map = new EnumMap<Kind, KindSpec>(Kind.class);
        for (var spec : OBJECT_SPECS) map.put(spec.kind(), spec);
        return Map.copyOf(map);
    }

    public static List<KindSpec> objectSpecs() {
        return OBJECT_SPECS;
    }

    public static KindSpec spec(Kind kind) {
        return kind == null ? null : SPEC_BY_KIND.get(kind);
    }

    public static List<Kind> creatableKinds() {
        return OBJECT_SPECS.stream().filter(KindSpec::creatable).map(KindSpec::kind).toList();
    }

    public static boolean isLadderKind(Kind kind) {
        var spec = spec(kind);
        return spec != null && !spec.action();
    }

    public static boolean supportsDomainWide(Kind kind) {
        var spec = spec(kind);
        return spec != null && spec.supportsDomainWide();
    }

    /**
     * For kinds without an explicit VIEW tier in their ladder, VIEW is an internal derived
     * read-definition verb satisfied by any held tier on the object and is never granted or stored.
     */
    public static boolean isDerivedReadVerb(Kind kind, Verb verb) {
        if (verb != Verb.VIEW || kind == null || kind == Kind.ENTRY || kind == Kind.SKILL) return false;
        var spec = spec(kind);
        return spec != null && (spec.action() || !spec.ladder().contains(Verb.VIEW));
    }

    public static boolean validGrantVerb(Kind kind, Verb verb) {
        if (kind == null || verb == null) return false;
        if (kind == Kind.ENTRY) return verb == Verb.ENTER;
        if (kind == Kind.SKILL) return false;
        var spec = spec(kind);
        if (spec == null) return false;
        if (verb == Verb.CREATE) return spec.creatable();
        return spec.instanceVerbs().contains(verb);
    }

    public static boolean validReadVerb(Kind kind, Verb verb) {
        if (kind == null || verb == null) return false;
        if (verb != Verb.USE && verb != Verb.VIEW && verb != Verb.EDIT) return false;
        return validGrantVerb(kind, verb) || isDerivedReadVerb(kind, verb);
    }

    /**
     * Expands a requested verb through the kind's tier ladder to the set of stored verbs that satisfy it.
     * Higher tiers include lower tiers on read (EDIT includes USE; AGENT EDIT includes VIEW and USE).
     */
    public static Set<Verb> satisfyingStoredVerbs(Kind kind, Verb requestedVerb) {
        if (kind == null || requestedVerb == null) return Set.of();
        if (requestedVerb == Verb.CREATE || requestedVerb == Verb.ENTER || requestedVerb == Verb.EXECUTE) {
            return validGrantVerb(kind, requestedVerb) ? Set.of(requestedVerb) : Set.of();
        }
        if (isDerivedReadVerb(kind, requestedVerb)) {
            var spec = spec(kind);
            return spec == null ? Set.of() : spec.instanceVerbs();
        }
        var spec = spec(kind);
        if (spec == null) return Set.of();
        if (spec.action()) {
            return requestedVerb == Verb.EDIT ? Set.of(Verb.EDIT) : Set.of();
        }
        int idx = spec.ladder().indexOf(requestedVerb);
        if (idx < 0) return Set.of();
        return Set.copyOf(spec.ladder().subList(idx, spec.ladder().size()));
    }

    /** Returns the highest explicit tier for a ladder kind, or null if none is present. */
    public static Verb highestLevel(Kind kind, Collection<Verb> verbs) {
        var spec = spec(kind);
        if (spec == null || spec.action() || verbs == null || verbs.isEmpty()) return null;
        Verb highest = null;
        for (var level : spec.ladder()) {
            if (verbs.contains(level)) highest = level;
        }
        return highest;
    }

    public static boolean isHigherOrEqual(Kind kind, Verb existing, Verb candidate) {
        var spec = spec(kind);
        if (spec == null || spec.action() || existing == null || candidate == null) return false;
        int existingIdx = spec.ladder().indexOf(existing);
        int candidateIdx = spec.ladder().indexOf(candidate);
        return existingIdx >= 0 && candidateIdx >= 0 && existingIdx >= candidateIdx;
    }

    public static String kindLabel(Kind kind, GovernancePanelCopy copy) {
        return copy.get("policy.kind." + kind.name().toLowerCase(Locale.ROOT));
    }

    public static String verbLabel(Verb verb, GovernancePanelCopy copy) {
        return copy.get("policy.verb." + verb.name().toLowerCase(Locale.ROOT));
    }

    public static String scopeKindLabel(GrantScope.Kind kind, GovernancePanelCopy copy) {
        return copy.get("policy.scope." + kind.name());
    }

    public static String scopeLabel(GrantScope scope, GovernancePanelCopy copy) {
        String label = scopeKindLabel(scope.kind(), copy);
        return scope.className() == null ? label : label + " (" + scope.className() + "." + scope.field() + ")";
    }

    public static String actionExecuteLabel(Collection<GrantScope> scopes, GovernancePanelCopy copy) {
        if (scopes == null || scopes.isEmpty()) return verbLabel(Verb.EXECUTE, copy);
        var unique = new LinkedHashSet<String>();
        for (var scope : scopes) {
            if (scope != null) unique.add(scopeLabel(scope, copy));
        }
        if (unique.isEmpty()) return verbLabel(Verb.EXECUTE, copy);
        return copy.format("objectPerm.executeWithScope", Map.of("scope", String.join(copy.get("objectPerm.listSeparator"), unique)));
    }

    public static String grantLevelLabel(Kind kind, Collection<Verb> verbs, Collection<GrantScope> scopes, GovernancePanelCopy copy) {
        if (verbs == null || verbs.isEmpty()) return "";
        if (kind == Kind.ENTRY && verbs.contains(Verb.ENTER)) return verbLabel(Verb.ENTER, copy);
        if (verbs.size() == 1 && verbs.contains(Verb.CREATE)) return verbLabel(Verb.CREATE, copy);
        var spec = spec(kind);
        if (spec != null && spec.action()) {
            var parts = new ArrayList<String>();
            if (verbs.contains(Verb.EXECUTE)) parts.add(actionExecuteLabel(scopes, copy));
            if (verbs.contains(Verb.EDIT)) parts.add(verbLabel(Verb.EDIT, copy));
            if (verbs.contains(Verb.CREATE)) parts.add(verbLabel(Verb.CREATE, copy));
            return String.join(" · ", parts);
        }
        var parts = new ArrayList<String>();
        var highest = highestLevel(kind, verbs);
        if (highest != null) parts.add(verbLabel(highest, copy));
        if (verbs.contains(Verb.CREATE)) parts.add(verbLabel(Verb.CREATE, copy));
        return String.join(" · ", parts);
    }

    public static String authorLevelLabel(Kind kind, GovernancePanelCopy copy) {
        var spec = spec(kind);
        if (spec != null && spec.action()) return copy.get("objectPerm.authorActionLevel");
        return verbLabel(spec != null ? spec.highestAuthorVerb() : Verb.EDIT, copy);
    }

    public static VocabularyView describe(GovernancePanelCopy copy) {
        var kinds = new ArrayList<KindDescriptor>();
        for (var spec : OBJECT_SPECS) {
            var levels = spec.ladder().stream()
                    .map(v -> new LevelOption(v.name(), verbLabel(v, copy)))
                    .toList();
            kinds.add(new KindDescriptor(spec.kind().name(), kindLabel(spec.kind(), copy), levels,
                    spec.action(), spec.supportsDomainWide(), spec.creatable()));
        }
        var kindLabels = new LinkedHashMap<String, String>();
        for (var kind : Kind.values()) kindLabels.put(kind.name(), kindLabel(kind, copy));

        var verbLabels = new LinkedHashMap<String, String>();
        for (var verb : Verb.values()) verbLabels.put(verb.name(), verbLabel(verb, copy));

        var scopes = new ArrayList<ScopeOption>();
        var scopeLabels = new LinkedHashMap<String, String>();
        for (var scope : SCOPE_ORDER) {
            var label = scopeKindLabel(scope, copy);
            scopes.add(new ScopeOption(scope.name(), label));
            scopeLabels.put(scope.name(), label);
        }

        var categories = new LinkedHashMap<String, String>();
        categories.put("entry", copy.get("effectiveAccess.category.entry"));
        categories.put("systemInterface", copy.get("effectiveAccess.category.systemInterface"));
        categories.put("object", copy.get("effectiveAccess.category.object"));
        categories.put("businessData", copy.get("effectiveAccess.category.businessData"));
        categories.put("workflowStep", copy.get("effectiveAccess.category.workflowStep"));

        var sources = new LinkedHashMap<String, String>();
        sources.put("domainWide", copy.get("objectPerm.domainWide"));
        sources.put("author", copy.get("objectPerm.author"));
        sources.put("authorAutomatic", copy.get("objectPerm.authorAutomatic"));
        sources.put("platformBuiltin", copy.get("objectPerm.platformBuiltin"));
        sources.put("platformBuiltinLevel", copy.get("objectPerm.platformBuiltinLevel"));
        sources.put("policy", copy.get("objectPerm.policy"));
        sources.put("workflowStep", copy.get("effectiveAccess.category.workflowStep"));

        var labels = new LinkedHashMap<String, String>();
        for (String key : List.of(
                "tabTitle", "intro", "colAudience", "colPermission", "colImpact", "colActions",
                "domainWide", "notOpen", "editOnlyDomainHint", "author", "authorAutomatic",
                "authorActionLevel", "platformBuiltin", "platformBuiltinLevel", "policy",
                "noRoles", "peopleCount", "allPeopleCount", "usedByEntries", "standaloneGrant",
                "addToPolicy", "addToPolicyTitle", "selectPolicy", "selectPermission",
                "allPoliciesGranted", "remove", "cancel", "confirm", "saved", "removed",
                "domainOpened", "domainClosed", "yes", "no", "none", "readOnlyNotice",
                "scopeClassPlaceholder", "scopeFieldPlaceholder", "missingObject",
                "myPermissionCol", "domainWideCol", "actionExecuteLabel", "actionEditLabel",
                "actionScopeLabel", "noPermission")) {
            labels.put(key, copy.get("objectPerm." + key));
        }

        return new VocabularyView(List.copyOf(kinds), Map.copyOf(kindLabels), Map.copyOf(verbLabels),
                List.copyOf(scopes), Map.copyOf(scopeLabels), Map.copyOf(categories),
                Map.copyOf(sources), Map.copyOf(labels));
    }
}
