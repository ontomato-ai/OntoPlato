package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.authorization.ObjectPermissionVocabulary;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * The single list of "kind x grantable verb x tab" the entry-and-object permission policy page draws from,
 * backed directly by {@link ObjectPermissionVocabulary}.
 */
final class PermissionPolicyGrantVocabulary {
    private PermissionPolicyGrantVocabulary() {}

    enum Tab {
        ENTRY("entry"),
        OBJECT("object");

        private final String key;

        Tab(String key) {
            this.key = key;
        }

        String key() {
            return key;
        }
    }

    /**
     * One grantable kind on the policy page. {@code field} is the form pointer that carries it.
     */
    record KindGrant(Kind kind, Tab tab, String field, Set<Verb> verbs) {
        boolean carriesCreation() {
            return verbs.contains(Verb.CREATE);
        }
    }

    static final String CREATE_KINDS_FIELD = "createKinds";

    static final List<KindGrant> GRANTS = buildGrants();

    private static List<KindGrant> buildGrants() {
        var list = new ArrayList<KindGrant>();
        list.add(new KindGrant(Kind.ENTRY, Tab.ENTRY, PermissionPolicyObjectForm.ENTRIES_FIELD, Set.of(Verb.ENTER)));
        for (var spec : ObjectPermissionVocabulary.objectSpecs()) {
            var verbs = new LinkedHashSet<Verb>(spec.instanceVerbs());
            if (spec.creatable()) verbs.add(Verb.CREATE);
            list.add(new KindGrant(spec.kind(), Tab.OBJECT, fieldForKind(spec.kind()), Set.copyOf(verbs)));
        }
        return List.copyOf(list);
    }

    static String fieldForKind(Kind kind) {
        return switch (kind) {
            case ENTRY -> PermissionPolicyObjectForm.ENTRIES_FIELD;
            case PANEL -> PermissionPolicyObjectForm.PANELS_FIELD;
            case PROJECTION -> PermissionPolicyObjectForm.PROJECTIONS_FIELD;
            case COMPONENT -> PermissionPolicyObjectForm.COMPONENTS_FIELD;
            case AGENT -> PermissionPolicyObjectForm.AGENTS_FIELD;
            case METRIC -> PermissionPolicyObjectForm.METRICS_FIELD;
            case READ_FUNCTION -> PermissionPolicyObjectForm.READ_FUNCTIONS_FIELD;
            case TRIGGER -> PermissionPolicyObjectForm.TRIGGERS_FIELD;
            case ACTION -> PermissionPolicyObjectForm.ACTIONS_FIELD;
            case WORKFLOW -> PermissionPolicyObjectForm.WORKFLOWS_FIELD;
            case WRITE_FUNCTION -> PermissionPolicyObjectForm.WRITE_FUNCTIONS_FIELD;
            case APPLICATION -> PermissionPolicyObjectForm.APPLICATIONS_FIELD;
            default -> throw new IllegalArgumentException("Unsupported grant kind: " + kind);
        };
    }

    static List<KindGrant> inTab(Tab tab) {
        return GRANTS.stream().filter(grant -> grant.tab() == tab).toList();
    }

    /** Every creatable object kind, in vocabulary order (including WORKFLOW). */
    static Set<String> creationKinds() {
        Set<String> names = new LinkedHashSet<>();
        for (Kind kind : ObjectPermissionVocabulary.creatableKinds()) {
            names.add(kind.name());
        }
        return names;
    }

    static String kindLabel(Kind kind, GovernancePanelCopy copy) {
        return ObjectPermissionVocabulary.kindLabel(kind, copy);
    }

    static JSONObject kindLabels(GovernancePanelCopy copy) {
        JSONObject labels = new JSONObject();
        for (Kind kind : Kind.values()) {
            labels.put(kind.name(), kindLabel(kind, copy));
        }
        return labels;
    }

    static JSONObject verbLabels(GovernancePanelCopy copy) {
        JSONObject labels = new JSONObject();
        for (Verb verb : Verb.values()) {
            labels.put(verb.name(), ObjectPermissionVocabulary.verbLabel(verb, copy));
        }
        return labels;
    }

    /** The tabs and the kinds each one carries, handed to the page so it never duplicates object definitions. */
    static JSONArray describe(GovernancePanelCopy copy) {
        return describe(copy, Map.of());
    }

    static JSONArray describe(GovernancePanelCopy copy, Map<Verb, String> restrictions) {
        Map<Verb, String> activeRestrictions = restrictions == null ? Map.of() : restrictions;
        JSONArray tabs = new JSONArray();
        for (Tab tab : Tab.values()) {
            JSONArray kinds = new JSONArray();
            for (KindGrant grant : inTab(tab)) {
                List<String> allowedVerbs = grant.verbs().stream()
                        .filter(verb -> !activeRestrictions.containsKey(verb))
                        .map(Enum::name)
                        .sorted(Comparator.naturalOrder())
                        .toList();
                JSONObject item = JSONObject.of(
                        "kind", grant.kind().name(),
                        "label", kindLabel(grant.kind(), copy),
                        "field", "/" + grant.field(),
                        "verbs", allowedVerbs);
                var spec = ObjectPermissionVocabulary.spec(grant.kind());
                if (spec != null) {
                    item.put("action", spec.action());
                    item.put("supportsDomainWide", spec.supportsDomainWide());
                    if (spec.action()) {
                        item.put("editField", "/" + PermissionPolicyObjectForm.ACTION_EDITS_FIELD);
                    } else {
                        JSONArray levels = new JSONArray();
                        for (Verb level : spec.ladder()) {
                            if (!activeRestrictions.containsKey(level)) {
                                levels.add(JSONObject.of(
                                        "id", level.name().toLowerCase(java.util.Locale.ROOT),
                                        "verb", level.name(),
                                        "label", ObjectPermissionVocabulary.verbLabel(level, copy)));
                            }
                        }
                        item.put("levels", levels);
                    }
                    if (!activeRestrictions.containsKey(Verb.CREATE) && spec.creatable()) {
                        item.put("creationField", "/" + CREATE_KINDS_FIELD);
                    }
                }
                kinds.add(item);
            }
            tabs.add(JSONObject.of(
                    "key", tab.key(),
                    "label", copy.get("policy.tab." + tab.key()),
                    "hint", copy.get("policy.tab." + tab.key() + ".hint"),
                    "kinds", kinds));
        }
        return tabs;
    }
}
