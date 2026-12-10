package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import java.util.Comparator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The one list of "kind × grantable verb × tab" the 入口与对象权限 page draws from.
 *
 * <p>{@code AuthorizationPolicies.requireGrant} decides whether a kind accepts a verb; this table only narrows that
 * decision to the verbs the plan hands out on the page (skills are never granted on their own, an agent's VIEW and
 * EDIT travel inside its tier, and an action's execution carries a scope). Both sides therefore read one vocabulary
 * instead of the page hand-writing its object tabs and creation kinds.
 */
final class PermissionPolicyGrantVocabulary {
    private PermissionPolicyGrantVocabulary() {}

    enum Tab {
        ENTRY("entry"),
        PRODUCT("product"),
        CAPABILITY("capability");

        private final String key;

        Tab(String key) {
            this.key = key;
        }

        String key() {
            return key;
        }
    }

    /**
     * One grantable kind on the page. {@code field} is the form pointer that carries it; the matrix fields carry a
     * per-target tier, the create fields a kind checklist, and {@code ACTIONS} a row-array with an explicit scope.
     */
    record KindGrant(Kind kind, Tab tab, String field, Set<Verb> verbs) {
        boolean carriesCreation() {
            return verbs.contains(Verb.CREATE);
        }
    }

    static final String CREATE_KINDS_FIELD = "createKinds";
    static final String CREATE_CAPABILITY_KINDS_FIELD = "createCapabilityKinds";

    static final List<KindGrant> GRANTS = List.of(
            new KindGrant(Kind.ENTRY, Tab.ENTRY, PermissionPolicyObjectForm.ENTRIES_FIELD, Set.of(Verb.ENTER)),
            new KindGrant(Kind.PANEL, Tab.PRODUCT, PermissionPolicyObjectForm.PANELS_FIELD, Set.of(Verb.USE, Verb.EDIT, Verb.CREATE)),
            new KindGrant(Kind.PROJECTION, Tab.PRODUCT, PermissionPolicyObjectForm.PROJECTIONS_FIELD, Set.of(Verb.USE, Verb.EDIT, Verb.CREATE)),
            new KindGrant(Kind.COMPONENT, Tab.PRODUCT, PermissionPolicyObjectForm.COMPONENTS_FIELD, Set.of(Verb.USE, Verb.EDIT, Verb.CREATE)),
            new KindGrant(Kind.AGENT, Tab.PRODUCT, PermissionPolicyObjectForm.AGENTS_FIELD, Set.of(Verb.USE, Verb.VIEW, Verb.EDIT, Verb.CREATE)),
            new KindGrant(Kind.APPLICATION, Tab.PRODUCT, PermissionPolicyObjectForm.APPLICATIONS_FIELD, Set.of(Verb.EDIT, Verb.CREATE)),
            new KindGrant(Kind.ACTION, Tab.CAPABILITY, PermissionPolicyObjectForm.ACTIONS_FIELD, Set.of(Verb.EXECUTE, Verb.EDIT, Verb.CREATE)),
            new KindGrant(Kind.METRIC, Tab.CAPABILITY, PermissionPolicyObjectForm.METRICS_FIELD, Set.of(Verb.USE, Verb.CREATE)),
            new KindGrant(Kind.READ_FUNCTION, Tab.CAPABILITY, PermissionPolicyObjectForm.READ_FUNCTIONS_FIELD, Set.of(Verb.USE, Verb.CREATE)),
            new KindGrant(Kind.WORKFLOW, Tab.CAPABILITY, PermissionPolicyObjectForm.WORKFLOWS_FIELD, Set.of(Verb.EDIT, Verb.CREATE)),
            new KindGrant(Kind.WRITE_FUNCTION, Tab.CAPABILITY, PermissionPolicyObjectForm.WRITE_FUNCTIONS_FIELD, Set.of(Verb.EDIT, Verb.CREATE)),
            new KindGrant(Kind.TRIGGER, Tab.CAPABILITY, PermissionPolicyObjectForm.TRIGGERS_FIELD, Set.of(Verb.VIEW, Verb.USE, Verb.EDIT, Verb.CREATE)));

    static List<KindGrant> inTab(Tab tab) {
        return GRANTS.stream().filter(grant -> grant.tab() == tab).toList();
    }

    /**
     * The kinds one creation field carries, in its tab's own order. Creating a workflow is its own item
     * ("新建流程"), so it never travels inside a batch of creation kinds.
     */
    static Set<String> creationKinds(String field) {
        Set<String> names = new LinkedHashSet<>();
        for (KindGrant grant : GRANTS) {
            if (carriesCreationInKinds(grant) && creationField(grant.tab()).equals(field)) names.add(grant.kind().name());
        }
        return names;
    }

    private static boolean carriesCreationInKinds(KindGrant grant) {
        return grant.carriesCreation() && grant.kind() != Kind.WORKFLOW;
    }

    /** Which of the two creation fields a tab's kinds are written to. */
    static String creationField(Tab tab) {
        return tab == Tab.PRODUCT ? CREATE_KINDS_FIELD : CREATE_CAPABILITY_KINDS_FIELD;
    }

    static String kindLabel(Kind kind, GovernancePanelCopy copy) {
        return copy.get("policy.kind." + kind.name().toLowerCase(Locale.ROOT));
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
            labels.put(verb.name(), copy.get("policy.verb." + verb.name().toLowerCase(Locale.ROOT)));
        }
        return labels;
    }

    /** The tabs and the kinds each one carries, handed to the page so it stops hand-writing its object tabs. */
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
                if (!activeRestrictions.containsKey(Verb.CREATE)) {
                    if (grant.kind() == Kind.WORKFLOW) {
                        item.put("creationField", "/" + PermissionPolicyObjectForm.WORKFLOW_CREATE_FIELD);
                    } else if (carriesCreationInKinds(grant)) {
                        item.put("creationField", "/" + creationField(grant.tab()));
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
