package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.field;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.fieldError;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.nonBlank;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.option;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.selectControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.textControl;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationEntryEvents;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.trigger.Trigger;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.schedules.PlatformTasks;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.agent.OntologyAgentLabels;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ObjectPermissionVocabulary;
import io.ontomato.dataengine.service.sys.panel.PermissionPolicyGrantVocabulary.Tab;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Collections;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

/**
 * Form descriptor and validator for management operations (interface policy) and concrete entry / object / agent /
 * class-create / action-scope grants (entry-and-object policy).
 *
 * <p>The entry-and-object tabs, their order and the kinds each one offers come from
 * {@link PermissionPolicyGrantVocabulary}; this owner only fills the fields that vocabulary names.
 */
@Component
@RequiredArgsConstructor
public class PermissionPolicyObjectForm {
    static final String MANAGEMENT_GROUPS_FIELD = "managementGroups";
    static final String MANAGEMENT_GROUP_CATALOG = "managementGroupCatalog";
    static final String ENTRIES_FIELD = "entryIds";
    static final String PANELS_FIELD = "panelGrants";
    static final String PROJECTIONS_FIELD = "projectionGrants";
    static final String COMPONENTS_FIELD = "componentGrants";
    static final String APPLICATIONS_FIELD = "applicationGrants";
    static final String METRICS_FIELD = "metricGrants";
    static final String READ_FUNCTIONS_FIELD = "readFunctionGrants";
    static final String AGENTS_FIELD = "agentGrants";
    static final String ACTIONS_FIELD = "actionGrants";
    static final String ACTION_EDITS_FIELD = "actionEditGrants";
    static final String WORKFLOWS_FIELD = "workflowGrants";
    static final String WRITE_FUNCTIONS_FIELD = "writeFunctionGrants";
    static final String TRIGGERS_FIELD = "triggerGrants";

    static final Set<String> OBJECT_GRANT_FIELDS = Set.of(
            ENTRIES_FIELD, PANELS_FIELD, PROJECTIONS_FIELD, COMPONENTS_FIELD, APPLICATIONS_FIELD,
            METRICS_FIELD, READ_FUNCTIONS_FIELD, AGENTS_FIELD, ACTIONS_FIELD, ACTION_EDITS_FIELD,
            WORKFLOWS_FIELD, WRITE_FUNCTIONS_FIELD, TRIGGERS_FIELD,
            PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD);

    /** Written fields of an entry-and-object policy. */
    static final Set<String> OBJECT_GRANT_POINTERS = Set.of(
            "/" + ENTRIES_FIELD,
            "/" + PANELS_FIELD,
            "/" + PROJECTIONS_FIELD,
            "/" + COMPONENTS_FIELD,
            "/" + APPLICATIONS_FIELD,
            "/" + METRICS_FIELD,
            "/" + READ_FUNCTIONS_FIELD,
            "/" + AGENTS_FIELD,
            "/" + ACTIONS_FIELD,
            "/" + ACTION_EDITS_FIELD,
            "/" + WORKFLOWS_FIELD,
            "/" + WRITE_FUNCTIONS_FIELD,
            "/" + TRIGGERS_FIELD,
            "/" + PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD);

    private static final String TIER_NONE = "none";
    private static final String TIER_VIEW = "view";
    private static final String TIER_USE = "use";
    private static final String TIER_EDIT = "edit";

    private static final List<Verb> RESTRICTION_VERB_ORDER = List.of(
            Verb.VIEW, Verb.USE, Verb.EDIT, Verb.EXECUTE, Verb.CREATE, Verb.ENTER);

    private static final Map<String, List<Verb>> OBJECT_TIER_VERBS = orderedTiers(
            TIER_NONE, List.of(),
            TIER_USE, List.of(Verb.USE),
            TIER_EDIT, List.of(Verb.EDIT));
    private static final Map<String, List<Verb>> EDIT_TIER_VERBS = orderedTiers(
            TIER_NONE, List.of(),
            TIER_EDIT, List.of(Verb.EDIT));
    private static final Map<String, List<Verb>> AGENT_TIER_VERBS = orderedTiers(
            TIER_NONE, List.of(),
            TIER_USE, List.of(Verb.USE),
            TIER_VIEW, List.of(Verb.VIEW),
            TIER_EDIT, List.of(Verb.EDIT));
    private static final JSONObject STRING_ARRAY_SCHEMA = PanelFormFields.arraySchema(PanelFormFields.schema("string"));
    private static final JSONObject TIER_MAP_SCHEMA = JSONObject.of(
            "type", "object",
            "additionalProperties", PanelFormFields.schema("string"));

    private final ApplicationCatalog applicationCatalog;
    private final ActionDao actionDao;
    private final MetricViewDao metricViewDao;
    private final FunctionDao functionDao;
    private final WorkflowDao workflowDao;
    private final PlatformTasks platformTasks;
    private final AdminService adminService;
    private final OntologyAgentLabels ontologyAgentLabels;

    public record CatalogItem(String id, String label, String description) {}

    // -------------------------------------------------------------------------
    // Interface policy: management function groups
    // -------------------------------------------------------------------------

    static String managementGroupLabel(String groupId, GovernancePanelCopy copy) {
        return copy.getOrDefault("policy.opGroup." + groupId, groupId);
    }

    static String managementGroupDescription(String groupId, GovernancePanelCopy copy) {
        String description = copy.getOrDefault("policy.opGroupDesc." + groupId, "");
        return description == null || description.isBlank() ? null : description;
    }

    static String managementGroupAccessLabel(
            ManagementOperations.Group group,
            ManagementOperations.Access access,
            GovernancePanelCopy copy) {
        if (access == ManagementOperations.Access.READ) {
            return copy.get("policy.access.read");
        }
        return group.supportsRead() ? copy.get("policy.access.readAndChange") : copy.get("policy.access.change");
    }

    static JSONArray managementGroupCatalog(List<ManagementOperations.Group> groups, GovernancePanelCopy copy) {
        JSONArray catalog = new JSONArray();
        for (ManagementOperations.Group group : groups) {
            JSONArray operations = new JSONArray();
            for (ManagementOperations.Operation op : group.operations()) {
                operations.add(JSONObject.of(
                        "id", op.id(),
                        "name", managementOperationLabel(op, copy),
                        "access", op.access().name()));
            }
            JSONObject entry = JSONObject.of(
                    "groupId", group.groupId(),
                    "name", managementGroupLabel(group.groupId(), copy),
                    "levels", group.levels().stream().map(Enum::name).toList(),
                    "operationCount", group.operationCount(),
                    "operations", operations);
            String description = managementGroupDescription(group.groupId(), copy);
            if (description != null) {
                entry.put("description", description);
            }
            catalog.add(entry);
        }
        return catalog;
    }

    static JSONArray managementGroupOptions(List<ManagementOperations.Group> groups, GovernancePanelCopy copy) {
        JSONArray options = new JSONArray();
        for (ManagementOperations.Group group : groups) {
            String label = managementGroupLabel(group.groupId(), copy);
            String badge = managementGroupAccessLabel(group, group.highestAccess(), copy);
            String countLabel = copy.format("policy.management.groupOpCount", Map.of("count", group.operationCount()));
            JSONObject opt = option(group.groupId(), label, countLabel + " · " + badge, null);
            opt.put("badge", badge);
            options.add(opt);
        }
        return options;
    }

    public void describeManagementGroups(
            List<ManagementOperations.Group> catalog,
            Map<String, ManagementOperations.Access> savedGroups,
            JSONObject draft,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        JSONArray rows = new JSONArray();
        JSONObject savedValue = new JSONObject();
        int totalOperations = 0;
        for (ManagementOperations.Group group : catalog) {
            totalOperations += group.operationCount();
            rows.add(matrixRow(
                    group.groupId(),
                    managementGroupLabel(group.groupId(), copy),
                    copy.format("policy.management.groupOpCount", Map.of("count", group.operationCount()))));
            ManagementOperations.Access granted = savedGroups.get(group.groupId());
            if (granted != null) {
                savedValue.put(group.groupId(), granted.name());
            }
        }
        JSONArray options = JSONArray.of(
                option(TIER_NONE, copy.get("objectPerm.none")),
                option(ManagementOperations.Access.READ.name(), copy.get("policy.access.read")),
                option(ManagementOperations.Access.CHANGE.name(), copy.get("policy.access.change")));
        JSONObject control = JSONObject.of(
                "kind", "choice-matrix",
                "presentation", "table",
                "rowHeader", copy.get("policy.management.groupColumn"),
                "choiceHeader", copy.get("policy.matrix.accessHeader"),
                "options", options,
                "rows", rows);
        fields.add(field(
                "/" + MANAGEMENT_GROUPS_FIELD,
                copy.get("policy.field.managementGroups"),
                control,
                TIER_MAP_SCHEMA,
                false, false, null,
                copy.format("policy.management.groupHelp", Map.of("groups", catalog.size(), "operations", totalOperations)),
                null, null, null, false));
        values.put(MANAGEMENT_GROUPS_FIELD, draft != null && draft.containsKey(MANAGEMENT_GROUPS_FIELD)
                ? draft.get(MANAGEMENT_GROUPS_FIELD) : savedValue);
        values.put(MANAGEMENT_GROUP_CATALOG, managementGroupCatalog(catalog, copy));
    }

    public Map<String, ManagementOperations.Access> parseManagementGroups(
            Object submitted,
            List<ManagementOperations.Group> catalog,
            Map<String, ManagementOperations.Access> currentGroups,
            boolean replaceAll,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (!(submitted instanceof Map<?, ?> map)) {
            errors.add(fieldError("/" + MANAGEMENT_GROUPS_FIELD, "invalid_value", copy.get("policy.error.objectRequired")));
            return Map.of();
        }
        Map<String, ManagementOperations.Group> byId = new LinkedHashMap<>();
        for (ManagementOperations.Group group : catalog) byId.put(group.groupId(), group);
        Map<String, ManagementOperations.Access> selected = replaceAll
                ? new LinkedHashMap<>()
                : new LinkedHashMap<>(currentGroups);
        for (Map.Entry<?, ?> entry : map.entrySet()) {
            String groupId = entry.getKey() instanceof String s ? s.trim() : "";
            String pointer = "/" + MANAGEMENT_GROUPS_FIELD + "/" + groupId;
            ManagementOperations.Group group = byId.get(groupId);
            if (group == null) {
                errors.add(fieldError(pointer, "invalid_option",
                        copy.format("policy.error.unknownChoice", Map.of("value", Objects.toString(entry.getKey(), "")))));
                continue;
            }
            Object raw = entry.getValue();
            if (raw == null || (raw instanceof String s && (s.isBlank() || TIER_NONE.equals(s)))) {
                selected.remove(groupId);
                continue;
            }
            ManagementOperations.Access access;
            if (!(raw instanceof String value)) {
                errors.add(fieldError(pointer, "invalid_option",
                        copy.format("policy.error.invalidTier", Map.of("field", managementGroupLabel(groupId, copy)))));
                continue;
            }
            try {
                access = ManagementOperations.Access.parse(value);
            } catch (IllegalArgumentException invalid) {
                errors.add(fieldError(pointer, "invalid_option",
                        copy.format("policy.error.invalidTier", Map.of("field", managementGroupLabel(groupId, copy)))));
                continue;
            }
            if (!group.supports(access)) {
                errors.add(fieldError(pointer, "invalid_option",
                        copy.format("policy.error.invalidTier", Map.of("field", managementGroupLabel(groupId, copy)))));
                continue;
            }
            selected.put(groupId, access);
        }
        return selected;
    }

    // -------------------------------------------------------------------------
    // Entry-and-object policy: entries, objects, agents, creation kinds, action scopes
    // -------------------------------------------------------------------------

    public void describeObjectGrants(
            SubjectContext subject,
            List<ObjectGrant> savedGrants,
            JSONObject draft,
            JSONObject workbenchCatalog,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        describeObjectGrants(subject, savedGrants, Map.of(), draft, workbenchCatalog, copy, fields, values);
    }

    public void describeObjectGrants(
            SubjectContext subject,
            List<ObjectGrant> savedGrants,
            Map<Verb, String> restrictions,
            JSONObject draft,
            JSONObject workbenchCatalog,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        Map<Verb, String> activeRestrictions = safeRestrictions(restrictions);
        String domainId = subject.identity().domainId();
        Map<Kind, Map<String, Set<Verb>>> verbsByKind = new LinkedHashMap<>();
        List<ObjectGrant> savedActionGrants = new ArrayList<>();
        Set<String> savedCreateKinds = new LinkedHashSet<>();
        Set<String> savedEntries = new LinkedHashSet<>();
        Set<String> validCreateKinds = PermissionPolicyGrantVocabulary.creationKinds();
        Set<String> detailEntries = detailEntryIds(domainId);

        for (ObjectGrant grant : savedGrants) {
            Kind kind = grant.target().kind();
            if (grant.verb() == Verb.CREATE) {
                if (validCreateKinds.contains(kind.name())) {
                    savedCreateKinds.add(kind.name());
                }
            } else if (kind == Kind.ENTRY && grant.verb() == Verb.ENTER) {
                if (!detailEntries.contains(grant.target().id())) {
                    savedEntries.add(grant.target().id());
                }
            } else if (kind == Kind.ACTION && grant.verb() == Verb.EXECUTE) {
                savedActionGrants.add(grant);
            } else {
                verbsByKind
                        .computeIfAbsent(kind, k -> new LinkedHashMap<>())
                        .computeIfAbsent(grant.target().id(), k -> new LinkedHashSet<>())
                        .add(grant.verb());
            }
        }

        // Tab 1: entries — directly checked and saved in the same transaction as companion objects.
        describeEntries(domainId, savedEntries, draft, copy, fields, values);

        // Tab 2: all objects unified under one tab in ObjectPermissionVocabulary order.
        describeTwoTierMatrix(PANELS_FIELD, Kind.PANEL, copy.get("policy.field.panelGrants"), Tab.OBJECT,
                catalogFromWorkbench(workbenchCatalog, "panels"),
                verbsByKind.getOrDefault(Kind.PANEL, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeTwoTierMatrix(PROJECTIONS_FIELD, Kind.PROJECTION, copy.get("policy.field.projectionGrants"), Tab.OBJECT,
                catalogFromWorkbench(workbenchCatalog, "projections"),
                verbsByKind.getOrDefault(Kind.PROJECTION, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeTwoTierMatrix(COMPONENTS_FIELD, Kind.COMPONENT, copy.get("policy.field.componentGrants"), Tab.OBJECT,
                catalogFromWorkbench(workbenchCatalog, "components"),
                verbsByKind.getOrDefault(Kind.COMPONENT, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeAgentMatrix(agentCatalog(workbenchCatalog, copy),
                verbsByKind.getOrDefault(Kind.AGENT, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeTwoTierMatrix(METRICS_FIELD, Kind.METRIC, copy.get("policy.field.metricGrants"), Tab.OBJECT,
                metricCatalog(domainId),
                verbsByKind.getOrDefault(Kind.METRIC, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeTwoTierMatrix(READ_FUNCTIONS_FIELD, Kind.READ_FUNCTION, copy.get("policy.field.readFunctionGrants"), Tab.OBJECT,
                readFunctionCatalog(domainId),
                verbsByKind.getOrDefault(Kind.READ_FUNCTION, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeTwoTierMatrix(TRIGGERS_FIELD, Kind.TRIGGER, copy.get("policy.field.triggerGrants"), Tab.OBJECT,
                triggerCatalog(platformTasks.policyTargets(subject)),
                verbsByKind.getOrDefault(Kind.TRIGGER, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeActionGrants(domainId, savedActionGrants, activeRestrictions, draft, copy, fields, values);
        describeEditMatrix(ACTION_EDITS_FIELD, Kind.ACTION, copy.get("policy.field.actionEditGrants"), Tab.OBJECT,
                actionCatalog(domainId),
                verbsByKind.getOrDefault(Kind.ACTION, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeEditMatrix(WORKFLOWS_FIELD, Kind.WORKFLOW, copy.get("policy.field.workflowGrants"), Tab.OBJECT,
                workflowCatalog(domainId),
                verbsByKind.getOrDefault(Kind.WORKFLOW, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeEditMatrix(WRITE_FUNCTIONS_FIELD, Kind.WRITE_FUNCTION, copy.get("policy.field.writeFunctionGrants"), Tab.OBJECT,
                writeFunctionCatalog(domainId),
                verbsByKind.getOrDefault(Kind.WRITE_FUNCTION, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeEditMatrix(APPLICATIONS_FIELD, Kind.APPLICATION, copy.get("policy.field.applicationGrants"), Tab.OBJECT,
                applicationCatalog(domainId, copy),
                verbsByKind.getOrDefault(Kind.APPLICATION, Map.of()), activeRestrictions, draft, copy, fields, values);
        describeCreateKinds(PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD,
                copy.get("policy.field.createKinds"), Tab.OBJECT,
                validCreateKinds, savedCreateKinds, activeRestrictions, draft, copy, fields, values);

        values.put("grantVocabulary", PermissionPolicyGrantVocabulary.describe(copy, activeRestrictions));
        String policyRestrictionNotice = restrictionNotice(restrictedVerbs(activeRestrictions.keySet(), activeRestrictions), copy);
        values.put("grantRestrictionNotice", policyRestrictionNotice == null ? "" : policyRestrictionNotice);
    }

    /** Candidates not yet granted in the effective form draft, for the add-object picker. */
    public JSONArray objectGrantCandidates(
            SubjectContext subject,
            String fieldName,
            List<ObjectGrant> savedGrants,
            JSONObject draft,
            JSONObject workbenchCatalog,
            GovernancePanelCopy copy) {
        return objectGrantCandidates(subject, fieldName, savedGrants, Map.of(), draft, workbenchCatalog, copy);
    }

    public JSONArray objectGrantCandidates(
            SubjectContext subject,
            String fieldName,
            List<ObjectGrant> savedGrants,
            Map<Verb, String> restrictions,
            JSONObject draft,
            JSONObject workbenchCatalog,
            GovernancePanelCopy copy) {
        Map<Verb, String> activeRestrictions = safeRestrictions(restrictions);
        boolean allKinds = fieldName == null || fieldName.isBlank() || "all".equals(fieldName);
        if (!allKinds && !fieldAcceptsGrants(fieldName, activeRestrictions)) {
            return new JSONArray();
        }
        Set<String> grantedIds = new LinkedHashSet<>();
        for (ObjectGrant grant : savedGrants) {
            Kind kind = grant.target().kind();
            if (grant.verb() != Verb.CREATE) {
                grantedIds.add(kind.name() + "\0" + grant.target().id());
            }
        }

        if (draft != null) {
            for (String matrixField : List.of(PANELS_FIELD, PROJECTIONS_FIELD, COMPONENTS_FIELD, APPLICATIONS_FIELD,
                    METRICS_FIELD, READ_FUNCTIONS_FIELD, WORKFLOWS_FIELD, WRITE_FUNCTIONS_FIELD, TRIGGERS_FIELD)) {
                JSONObject matrix = draft.getJSONObject(matrixField);
                if (matrix == null) continue;
                Kind kind = kindForField(matrixField);
                if (kind == null) continue;
                grantedIds.removeIf(key -> key.startsWith(kind.name() + "\0"));
                for (Map.Entry<String, Object> item : matrix.entrySet()) {
                    if (!TIER_NONE.equals(String.valueOf(item.getValue()))) grantedIds.add(kind.name() + "\0" + item.getKey());
                }
            }
            JSONObject agents = draft.getJSONObject(AGENTS_FIELD);
            if (agents != null) {
                grantedIds.removeIf(key -> key.startsWith(Kind.AGENT.name() + "\0"));
                for (Map.Entry<String, Object> item : agents.entrySet()) {
                    if (!TIER_NONE.equals(String.valueOf(item.getValue()))) grantedIds.add(Kind.AGENT.name() + "\0" + item.getKey());
                }
            }
            if (draft.containsKey(ACTIONS_FIELD) || draft.containsKey(ACTION_EDITS_FIELD)) {
                grantedIds.removeIf(key -> key.startsWith(Kind.ACTION.name() + "\0"));
                JSONArray actions = draft.getJSONArray(ACTIONS_FIELD);
                if (actions != null) {
                    for (Object raw : actions) {
                        if (raw instanceof Map<?, ?> map && map.get("actionId") instanceof String id) {
                            grantedIds.add(Kind.ACTION.name() + "\0" + id);
                        }
                    }
                }
                JSONObject actionEdits = draft.getJSONObject(ACTION_EDITS_FIELD);
                if (actionEdits != null) {
                    for (Map.Entry<String, Object> item : actionEdits.entrySet()) {
                        if (!TIER_NONE.equals(String.valueOf(item.getValue()))) grantedIds.add(Kind.ACTION.name() + "\0" + item.getKey());
                    }
                }
            }
        }

        JSONArray result = new JSONArray();
        if (PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD.equals(fieldName)) {
            Set<String> offered = PermissionPolicyGrantVocabulary.creationKinds();
            Set<String> existing = new LinkedHashSet<>();
            for (ObjectGrant grant : savedGrants) {
                if (grant.verb() == Verb.CREATE) existing.add(grant.target().kind().name());
            }
            JSONArray draftKinds = draft == null ? null : draft.getJSONArray(fieldName);
            if (draftKinds != null) {
                existing.clear();
                for (Object raw : draftKinds) existing.add(String.valueOf(raw));
            }
            for (String kindName : offered) {
                if (!existing.contains(kindName)) {
                    Kind k = Kind.valueOf(kindName);
                    result.add(candidate(kindName, ObjectPermissionVocabulary.kindLabel(k, copy), null, kindName,
                            ObjectPermissionVocabulary.kindLabel(k, copy), PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD));
                }
            }
            return result;
        }

        if (allKinds) {
            for (var spec : ObjectPermissionVocabulary.objectSpecs()) {
                String kindField = PermissionPolicyGrantVocabulary.fieldForKind(spec.kind());
                boolean accepts = spec.action()
                        ? fieldAcceptsGrants(ACTIONS_FIELD, activeRestrictions) || fieldAcceptsGrants(ACTION_EDITS_FIELD, activeRestrictions)
                        : fieldAcceptsGrants(kindField, activeRestrictions);
                if (!accepts) continue;
                String targetField = spec.action() && !fieldAcceptsGrants(ACTIONS_FIELD, activeRestrictions)
                        ? ACTION_EDITS_FIELD : kindField;
                String kindLabel = ObjectPermissionVocabulary.kindLabel(spec.kind(), copy);
                for (CatalogItem item : catalogForKind(subject, spec.kind(), workbenchCatalog, copy)) {
                    if (!grantedIds.contains(spec.kind().name() + "\0" + item.id())) {
                        result.add(candidate(item.id(), item.label(), item.description(), spec.kind().name(), kindLabel, targetField));
                    }
                }
            }
            return result;
        }

        Kind kind = kindForField(fieldName);
        if (kind == null) return result;
        String kindLabel = ObjectPermissionVocabulary.kindLabel(kind, copy);
        for (CatalogItem item : catalogForKind(subject, kind, workbenchCatalog, copy)) {
            if (!grantedIds.contains(kind.name() + "\0" + item.id())) {
                result.add(candidate(item.id(), item.label(), item.description(), kind.name(), kindLabel, fieldName));
            }
        }
        return result;
    }

    private List<CatalogItem> catalogForKind(SubjectContext subject, Kind kind, JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        String domainId = subject.identity().domainId();
        return switch (kind) {
            case PANEL -> catalogFromWorkbench(workbenchCatalog, "panels");
            case PROJECTION -> catalogFromWorkbench(workbenchCatalog, "projections");
            case COMPONENT -> catalogFromWorkbench(workbenchCatalog, "components");
            case AGENT -> agentCatalog(workbenchCatalog, copy);
            case APPLICATION -> applicationCatalog(domainId, copy);
            case ACTION -> actionCatalog(domainId);
            case METRIC -> metricCatalog(domainId);
            case READ_FUNCTION -> readFunctionCatalog(domainId);
            case WORKFLOW -> workflowCatalog(domainId);
            case WRITE_FUNCTION -> writeFunctionCatalog(domainId);
            case TRIGGER -> triggerCatalog(platformTasks.policyTargets(subject));
            default -> List.of();
        };
    }

    private static Kind kindForField(String fieldName) {
        return switch (fieldName) {
            case PANELS_FIELD -> Kind.PANEL;
            case PROJECTIONS_FIELD -> Kind.PROJECTION;
            case COMPONENTS_FIELD -> Kind.COMPONENT;
            case AGENTS_FIELD -> Kind.AGENT;
            case APPLICATIONS_FIELD -> Kind.APPLICATION;
            case ACTIONS_FIELD, ACTION_EDITS_FIELD -> Kind.ACTION;
            case METRICS_FIELD -> Kind.METRIC;
            case READ_FUNCTIONS_FIELD -> Kind.READ_FUNCTION;
            case WORKFLOWS_FIELD -> Kind.WORKFLOW;
            case WRITE_FUNCTIONS_FIELD -> Kind.WRITE_FUNCTION;
            case TRIGGERS_FIELD -> Kind.TRIGGER;
            default -> null;
        };
    }

    private static JSONObject candidate(String id, String label, String description, String kind, String kindLabel, String field) {
        JSONObject item = JSONObject.of(
                "id", id,
                "label", label == null || label.isBlank() ? id : label,
                "kind", kind,
                "kindLabel", kindLabel,
                "field", field);
        if (description != null && !description.isBlank()) item.put("description", description);
        return item;
    }

    public record ObjectGrantChanges(Set<ObjectGrant> toRemove, List<ObjectGrant> toAdd) {
        public boolean isEmpty() {
            return toRemove.isEmpty() && toAdd.isEmpty();
        }
    }

    /**
     * Computes only the actually changed grants from the submitted patch so untouched objects and
     * unrecognized legacy rows on the same policy are neither re-submitted nor re-validated.
     */
    public ObjectGrantChanges diffObjectGrantChanges(
            String domainId,
            String policyId,
            List<ObjectGrant> currentGrants,
            Map<Verb, String> restrictions,
            JSONObject patch,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        return diffObjectGrantChanges(domainId, policyId, currentGrants, restrictions, patch, null, errors, copy);
    }

    public ObjectGrantChanges diffObjectGrantChanges(
            String domainId,
            String policyId,
            List<ObjectGrant> currentGrants,
            Map<Verb, String> restrictions,
            JSONObject patch,
            Object rawCompanionChanges,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        Map<Verb, String> activeRestrictions = safeRestrictions(restrictions);
        Set<ObjectGrant> toRemove = new LinkedHashSet<>();
        List<ObjectGrant> toAdd = new ArrayList<>();

        if (patch.containsKey(ENTRIES_FIELD)) {
            List<ObjectGrant> parsed = new ArrayList<>();
            Set<String> detailEntries = detailEntryIds(domainId);
            Set<ObjectGrant> existing = currentGrants.stream()
                    .filter(g -> g.target().kind() == Kind.ENTRY && g.verb() == Verb.ENTER)
                    .collect(Collectors.toCollection(LinkedHashSet::new));
            Set<String> existingIds = existing.stream()
                    .map(g -> g.target().id())
                    .filter(id -> !detailEntries.contains(id))
                    .collect(Collectors.toSet());
            Set<String> knownIds = applicationCatalog == null
                    ? null
                    : entryCatalog(domainId, copy).stream()
                            .map(EntryItem::id)
                            .collect(Collectors.toSet());
            parseEntries(domainId, policyId, patch.get(ENTRIES_FIELD), knownIds, existingIds, detailEntries, parsed, errors, copy);
            Set<ObjectGrant> desired = new LinkedHashSet<>(parsed);
            existing.stream().filter(g -> !desired.contains(g)).forEach(toRemove::add);
            desired.stream().filter(g -> !existing.contains(g)).forEach(toAdd::add);
        }

        diffLadderField(domainId, policyId, Kind.PANEL, PANELS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseTwoTierMatrix(domainId, policyId, Kind.PANEL, PANELS_FIELD, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);
        diffLadderField(domainId, policyId, Kind.PROJECTION, PROJECTIONS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseTwoTierMatrix(domainId, policyId, Kind.PROJECTION, PROJECTIONS_FIELD, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);
        diffLadderField(domainId, policyId, Kind.COMPONENT, COMPONENTS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseTwoTierMatrix(domainId, policyId, Kind.COMPONENT, COMPONENTS_FIELD, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);
        diffLadderField(domainId, policyId, Kind.APPLICATION, APPLICATIONS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseEditMatrix(domainId, policyId, Kind.APPLICATION, APPLICATIONS_FIELD, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);
        diffLadderField(domainId, policyId, Kind.METRIC, METRICS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseTwoTierMatrix(domainId, policyId, Kind.METRIC, METRICS_FIELD, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);
        diffLadderField(domainId, policyId, Kind.READ_FUNCTION, READ_FUNCTIONS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseTwoTierMatrix(domainId, policyId, Kind.READ_FUNCTION, READ_FUNCTIONS_FIELD, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);
        diffLadderField(domainId, policyId, Kind.AGENT, AGENTS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseAgentMatrix(domainId, policyId, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);
        diffLadderField(domainId, policyId, Kind.WORKFLOW, WORKFLOWS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseEditMatrix(domainId, policyId, Kind.WORKFLOW, WORKFLOWS_FIELD, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);
        diffLadderField(domainId, policyId, Kind.WRITE_FUNCTION, WRITE_FUNCTIONS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseEditMatrix(domainId, policyId, Kind.WRITE_FUNCTION, WRITE_FUNCTIONS_FIELD, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);
        diffLadderField(domainId, policyId, Kind.TRIGGER, TRIGGERS_FIELD, currentGrants, patch, activeRestrictions, errors, copy,
                (raw, out) -> parseTwoTierMatrix(domainId, policyId, Kind.TRIGGER, TRIGGERS_FIELD, raw, activeRestrictions, out, errors, copy),
                toRemove, toAdd);

        if (patch.containsKey(ACTION_EDITS_FIELD)) {
            List<ObjectGrant> parsed = new ArrayList<>();
            parseEditMatrix(domainId, policyId, Kind.ACTION, ACTION_EDITS_FIELD, patch.get(ACTION_EDITS_FIELD), activeRestrictions, parsed, errors, copy);
            Set<ObjectGrant> existing = currentGrants.stream()
                    .filter(g -> g.target().kind() == Kind.ACTION && g.verb() == Verb.EDIT)
                    .collect(Collectors.toCollection(LinkedHashSet::new));
            Set<ObjectGrant> desired = new LinkedHashSet<>(parsed);
            existing.stream().filter(g -> !desired.contains(g)).forEach(toRemove::add);
            desired.stream().filter(g -> !existing.contains(g)).forEach(toAdd::add);
        }

        if (patch.containsKey(ACTIONS_FIELD)) {
            List<ObjectGrant> parsed = new ArrayList<>();
            parseActionGrants(domainId, policyId, patch.get(ACTIONS_FIELD), activeRestrictions, parsed, errors, copy);
            Set<ObjectGrant> existing = currentGrants.stream()
                    .filter(g -> g.target().kind() == Kind.ACTION && g.verb() == Verb.EXECUTE)
                    .collect(Collectors.toCollection(LinkedHashSet::new));
            Set<ObjectGrant> desired = new LinkedHashSet<>(parsed);
            existing.stream().filter(g -> !desired.contains(g)).forEach(toRemove::add);
            desired.stream().filter(g -> !existing.contains(g)).forEach(toAdd::add);
        }

        if (patch.containsKey(PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD)) {
            List<ObjectGrant> parsed = new ArrayList<>();
            parseCreateKinds(domainId, policyId, PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD,
                    patch.get(PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD), activeRestrictions, parsed, errors, copy);
            Set<Kind> creatable = Set.copyOf(ObjectPermissionVocabulary.creatableKinds());
            Set<ObjectGrant> existing = currentGrants.stream()
                    .filter(g -> g.verb() == Verb.CREATE && creatable.contains(g.target().kind()))
                    .collect(Collectors.toCollection(LinkedHashSet::new));
            Set<ObjectGrant> desired = new LinkedHashSet<>(parsed);
            existing.stream().filter(g -> !desired.contains(g)).forEach(toRemove::add);
            desired.stream().filter(g -> !existing.contains(g)).forEach(toAdd::add);
        }

        if (rawCompanionChanges != null) {
            applyEntryCompanionChanges(
                    domainId, policyId, currentGrants, activeRestrictions, rawCompanionChanges, toRemove, toAdd, errors, copy);
        }

        return new ObjectGrantChanges(Set.copyOf(toRemove), List.copyOf(toAdd));
    }

    private void applyEntryCompanionChanges(
            String domainId,
            String policyId,
            List<ObjectGrant> currentGrants,
            Map<Verb, String> restrictions,
            Object rawCompanionChanges,
            Set<ObjectGrant> toRemove,
            List<ObjectGrant> toAdd,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (!(rawCompanionChanges instanceof Map<?, ?> map)) {
            errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_value", copy.get("policy.error.objectRequired")));
            return;
        }
        record TargetKey(Kind kind, String id, Verb verb) {}
        Set<TargetKey> explicitTargets = new LinkedHashSet<>();
        for (ObjectGrant grant : toRemove) {
            explicitTargets.add(new TargetKey(grant.target().kind(), grant.target().id(), grant.verb()));
        }
        for (ObjectGrant grant : toAdd) {
            explicitTargets.add(new TargetKey(grant.target().kind(), grant.target().id(), grant.verb()));
        }
        if (map.get("remove") instanceof Collection<?> removeList) {
            for (Object entry : removeList) {
                ObjectGrant parsed = parseCompanionGrant(domainId, policyId, entry, errors, copy);
                if (parsed == null) continue;
                TargetKey key = new TargetKey(parsed.target().kind(), parsed.target().id(), parsed.verb());
                if (explicitTargets.contains(key)) continue;
                for (ObjectGrant existing : currentGrants) {
                    if (!existing.target().equals(parsed.target()) || existing.verb() != parsed.verb()) continue;
                    if (parsed.scope() != null && !Objects.equals(existing.scope(), parsed.scope())) continue;
                    toRemove.add(existing);
                }
            }
        }
        if (map.get("add") instanceof Collection<?> addList) {
            for (Object entry : addList) {
                ObjectGrant parsed = parseCompanionGrant(domainId, policyId, entry, errors, copy);
                if (parsed == null) continue;
                if (restrictions.containsKey(parsed.verb())) {
                    errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_option", restrictions.get(parsed.verb())));
                    continue;
                }
                TargetKey key = new TargetKey(parsed.target().kind(), parsed.target().id(), parsed.verb());
                if (explicitTargets.contains(key)) continue;
                boolean alreadySatisfied = currentGrants.stream().anyMatch(existing -> {
                    if (!existing.target().equals(parsed.target())) return false;
                    if (parsed.target().kind() == Kind.ACTION && parsed.verb() == Verb.EXECUTE) {
                        return existing.verb() == Verb.EXECUTE && Objects.equals(existing.scope(), parsed.scope());
                    }
                    if (ObjectPermissionVocabulary.isLadderKind(parsed.target().kind())) {
                        return ObjectPermissionVocabulary.isHigherOrEqual(parsed.target().kind(), existing.verb(), parsed.verb());
                    }
                    return existing.verb() == parsed.verb();
                });
                if (!alreadySatisfied && !toAdd.contains(parsed)) {
                    toAdd.add(parsed);
                }
            }
        }
    }

    private ObjectGrant parseCompanionGrant(
            String domainId,
            String policyId,
            Object raw,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (!(raw instanceof Map<?, ?> item)) {
            errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_value", copy.get("policy.error.objectRequired")));
            return null;
        }
        String kindName = nonBlank(item.get("kind") == null ? null : String.valueOf(item.get("kind")));
        String targetId = nonBlank(item.get("id") == null ? null : String.valueOf(item.get("id")));
        String verbName = nonBlank(item.get("verb") == null ? null : String.valueOf(item.get("verb")));
        if (kindName == null || targetId == null || verbName == null) {
            errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_value", copy.get("policy.error.objectRequired")));
            return null;
        }
        Kind kind;
        Verb verb;
        try {
            kind = Kind.valueOf(kindName);
            verb = Verb.valueOf(verbName);
        } catch (IllegalArgumentException e) {
            errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_option",
                    copy.get("panels.governance.policy.error.acceptedObjectRequired")));
            return null;
        }
        if (kind == Kind.ENTRY) {
            errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_option",
                    copy.get("panels.governance.policy.error.acceptedObjectRequired")));
            return null;
        }
        GrantScope grantScope = null;
        if (kind == Kind.ACTION && verb == Verb.EXECUTE) {
            Object rawScope = item.get("scope");
            if (rawScope == null) {
                grantScope = GrantScope.ALL;
            } else if (rawScope instanceof Map<?, ?> scopeMap) {
                String scopeKindRaw = nonBlank(scopeMap.get("kind") == null ? null : String.valueOf(scopeMap.get("kind")));
                String className = nonBlank(scopeMap.get("className") == null ? null : String.valueOf(scopeMap.get("className")));
                String field = nonBlank(scopeMap.get("field") == null ? null : String.valueOf(scopeMap.get("field")));
                try {
                    GrantScope.Kind scopeKind = scopeKindRaw == null ? null : GrantScope.Kind.valueOf(scopeKindRaw);
                    if (scopeKind == null) {
                        errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_option", copy.get("policy.error.scopeInvalid")));
                        return null;
                    }
                    grantScope = scopeKind == GrantScope.Kind.all
                            ? GrantScope.ALL
                            : new GrantScope(scopeKind, className, field);
                } catch (IllegalArgumentException e) {
                    errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_value", e.getMessage()));
                    return null;
                }
            } else {
                errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_value",
                    copy.get("panels.governance.policy.error.acceptedObjectRequired")));
                return null;
            }
        }
        return new ObjectGrant(policyId, new ObjectTarget(domainId, kind, targetId), verb, grantScope);
    }

    @FunctionalInterface
    private interface MatrixParser {
        void parse(Object raw, List<ObjectGrant> out);
    }

    private void diffLadderField(
            String domainId,
            String policyId,
            Kind kind,
            String fieldName,
            List<ObjectGrant> currentGrants,
            JSONObject patch,
            Map<Verb, String> restrictions,
            List<ObjectNode> errors,
            GovernancePanelCopy copy,
            MatrixParser parser,
            Set<ObjectGrant> toRemove,
            List<ObjectGrant> toAdd) {
        if (!patch.containsKey(fieldName)) return;
        List<ObjectGrant> parsed = new ArrayList<>();
        parser.parse(patch.get(fieldName), parsed);

        Map<String, List<ObjectGrant>> existingByKey = new LinkedHashMap<>();
        for (ObjectGrant grant : currentGrants) {
            if (grant.target().kind() != kind || grant.verb() == Verb.CREATE) continue;
            if (!ObjectPermissionVocabulary.validGrantVerb(kind, grant.verb())) continue;
            existingByKey.computeIfAbsent(grant.target().id(), ignored -> new ArrayList<>()).add(grant);
        }
        Map<String, ObjectGrant> desiredByKey = new LinkedHashMap<>();
        for (ObjectGrant grant : parsed) {
            desiredByKey.put(grant.target().id(), grant);
        }

        Set<String> allKeys = new LinkedHashSet<>(existingByKey.keySet());
        allKeys.addAll(desiredByKey.keySet());
        for (String key : allKeys) {
            List<ObjectGrant> existingRows = existingByKey.getOrDefault(key, List.of());
            Verb existingHighest = ObjectPermissionVocabulary.highestLevel(kind,
                    existingRows.stream().map(ObjectGrant::verb).toList());
            ObjectGrant desired = desiredByKey.get(key);
            Verb desiredVerb = desired == null ? null : desired.verb();
            if (Objects.equals(existingHighest, desiredVerb) && existingRows.size() <= 1) continue;
            if (desired != null) {
                toAdd.add(desired);
            } else {
                toRemove.addAll(existingRows);
            }
        }
    }

    public List<ObjectGrant> mergeObjectGrantChanges(
            String domainId,
            String policyId,
            List<ObjectGrant> currentGrants,
            JSONObject patch,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        return mergeObjectGrantChanges(domainId, policyId, currentGrants, Map.of(), patch, errors, copy);
    }

    public List<ObjectGrant> mergeObjectGrantChanges(
            String domainId,
            String policyId,
            List<ObjectGrant> currentGrants,
            Map<Verb, String> restrictions,
            JSONObject patch,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        Map<Verb, String> activeRestrictions = safeRestrictions(restrictions);
        List<ObjectGrant> result = new ArrayList<>();
        Set<Kind> clearedCreateKinds = clearedCreateKinds(patch);

        for (ObjectGrant existing : currentGrants) {
            Kind kind = existing.target().kind();
            boolean replaced = (existing.verb() == Verb.CREATE && clearedCreateKinds.contains(kind))
                    || (kind == Kind.PANEL && existing.verb() != Verb.CREATE && patch.containsKey(PANELS_FIELD))
                    || (kind == Kind.PROJECTION && existing.verb() != Verb.CREATE && patch.containsKey(PROJECTIONS_FIELD))
                    || (kind == Kind.COMPONENT && existing.verb() != Verb.CREATE && patch.containsKey(COMPONENTS_FIELD))
                    || (kind == Kind.APPLICATION && existing.verb() != Verb.CREATE && patch.containsKey(APPLICATIONS_FIELD))
                    || (kind == Kind.METRIC && existing.verb() != Verb.CREATE && patch.containsKey(METRICS_FIELD))
                    || (kind == Kind.READ_FUNCTION && existing.verb() != Verb.CREATE && patch.containsKey(READ_FUNCTIONS_FIELD))
                    || (kind == Kind.AGENT && existing.verb() != Verb.CREATE && patch.containsKey(AGENTS_FIELD))
                    || (kind == Kind.WORKFLOW && existing.verb() == Verb.EDIT && patch.containsKey(WORKFLOWS_FIELD))
                    || (kind == Kind.WRITE_FUNCTION && existing.verb() != Verb.CREATE && patch.containsKey(WRITE_FUNCTIONS_FIELD))
                    || (kind == Kind.TRIGGER && existing.verb() != Verb.CREATE && patch.containsKey(TRIGGERS_FIELD))
                    || (kind == Kind.ACTION && existing.verb() == Verb.EXECUTE && patch.containsKey(ACTIONS_FIELD))
                    || (kind == Kind.ACTION && existing.verb() == Verb.EDIT && patch.containsKey(ACTION_EDITS_FIELD));
            if (!replaced) {
                result.add(existing);
            }
        }

        if (patch.containsKey(PANELS_FIELD)) {
            parseTwoTierMatrix(domainId, policyId, Kind.PANEL, PANELS_FIELD, patch.get(PANELS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(PROJECTIONS_FIELD)) {
            parseTwoTierMatrix(domainId, policyId, Kind.PROJECTION, PROJECTIONS_FIELD, patch.get(PROJECTIONS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(COMPONENTS_FIELD)) {
            parseTwoTierMatrix(domainId, policyId, Kind.COMPONENT, COMPONENTS_FIELD, patch.get(COMPONENTS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(APPLICATIONS_FIELD)) {
            parseEditMatrix(domainId, policyId, Kind.APPLICATION, APPLICATIONS_FIELD, patch.get(APPLICATIONS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(METRICS_FIELD)) {
            parseTwoTierMatrix(domainId, policyId, Kind.METRIC, METRICS_FIELD, patch.get(METRICS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(READ_FUNCTIONS_FIELD)) {
            parseTwoTierMatrix(domainId, policyId, Kind.READ_FUNCTION, READ_FUNCTIONS_FIELD, patch.get(READ_FUNCTIONS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(AGENTS_FIELD)) {
            parseAgentMatrix(domainId, policyId, patch.get(AGENTS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(ACTIONS_FIELD)) {
            parseActionGrants(domainId, policyId, patch.get(ACTIONS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(ACTION_EDITS_FIELD)) {
            parseEditMatrix(domainId, policyId, Kind.ACTION, ACTION_EDITS_FIELD, patch.get(ACTION_EDITS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(WORKFLOWS_FIELD)) {
            parseEditMatrix(domainId, policyId, Kind.WORKFLOW, WORKFLOWS_FIELD, patch.get(WORKFLOWS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(WRITE_FUNCTIONS_FIELD)) {
            parseEditMatrix(domainId, policyId, Kind.WRITE_FUNCTION, WRITE_FUNCTIONS_FIELD,
                    patch.get(WRITE_FUNCTIONS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(TRIGGERS_FIELD)) {
            parseTwoTierMatrix(domainId, policyId, Kind.TRIGGER, TRIGGERS_FIELD, patch.get(TRIGGERS_FIELD), activeRestrictions, result, errors, copy);
        }
        if (patch.containsKey(PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD)) {
            parseCreateKinds(domainId, policyId, PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD,
                    patch.get(PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD),
                    activeRestrictions, result, errors, copy);
        }
        return result;
    }

    private static Set<Kind> clearedCreateKinds(JSONObject patch) {
        if (!patch.containsKey(PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD)) return Set.of();
        return Set.copyOf(ObjectPermissionVocabulary.creatableKinds());
    }

    // -------------------------------------------------------------------------
    // Entries: read-only view, written only through the entry grant operation
    // -------------------------------------------------------------------------

    /** One entry a policy can grant, named the way its application and page name it. */
    public record EntryItem(String id, String label, String applicationLabel, String groupLabel, String path) {}

    /**
     * Every entry of this domain, named for the reader: the page's own name and the application it belongs to. The
     * member's effective-permission page and the policy form both read the same list, so an entry reads the same in
     * both places.
     */
    public Set<String> detailEntryIds(String domainId) {
        return applicationCatalog == null ? Set.of() : applicationCatalog.detailEntryIds(domainId);
    }

    public List<EntryItem> entryCatalog(String domainId, GovernancePanelCopy copy) {
        List<EntryItem> items = new ArrayList<>();
        Set<String> seen = new LinkedHashSet<>();
        for (var application : applicationCatalog.entriesInDomain(domainId)) {
            JSONObject app = application.application();
            String appId = app.getString("id");
            if (appId == null || appId.isBlank()) continue;
            String appLabel = localizedName(app.getJSONObject("names"), appId, copy);
            Map<String, String> groupLabels = new LinkedHashMap<>();
            List<ApplicationCatalog.Group> groups = app.getList("groups", ApplicationCatalog.Group.class);
            if (groups != null) {
                for (ApplicationCatalog.Group group : groups) {
                    if (group != null && nonBlank(group.key()) != null) {
                        groupLabels.put(group.key(), localizedMapName(group.names(), copy));
                    }
                }
            }
            for (var use : application.entries()) {
                if (use == null || nonBlank(use.id()) == null || use.isDetailEntry()) continue;
                String entryId = ApplicationEntryEvents.entryId(appId, use.id());
                if (!seen.add(entryId)) continue;
                String entryLabel = use.displayName(copy.locale());
                items.add(new EntryItem(entryId, entryLabel, appLabel,
                        use.groupKey() != null ? groupLabels.get(use.groupKey()) : null,
                        nonBlank(use.path()) != null ? use.path() : entryId));
            }
        }
        return items;
    }

    private void describeEntries(
            String domainId,
            Set<String> savedEntries,
            JSONObject draft,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        JSONArray options = new JSONArray();
        Set<String> seen = new LinkedHashSet<>();

        for (EntryItem entry : entryCatalog(domainId, copy)) {
            if (!seen.add(entry.id())) continue;
            JSONObject opt = PanelFormFields.option(entry.id(), entry.label(), entry.id(), false, null);
            opt.put("groupPath", entry.groupLabel() != null
                    ? List.of(entry.applicationLabel(), entry.groupLabel())
                    : List.of(entry.applicationLabel()));
            options.add(opt);
        }

        // Keep granted entries the catalog no longer lists so the page still shows them.
        for (String existing : savedEntries) {
            if (seen.add(existing)) {
                JSONObject opt = option(existing, existing, existing, null);
                opt.put("groupPath", List.of(copy.get("policy.entry.otherGroup")));
                options.add(opt);
            }
        }

        JSONObject control = JSONObject.of(
                "kind", "select",
                "options", options,
                "multiple", true,
                "presentation", "checklist");
        fields.add(field(
                "/" + ENTRIES_FIELD,
                copy.get("policy.field.entryGrants"),
                control,
                STRING_ARRAY_SCHEMA,
                false, false,
                null,
                copy.get("policy.tab.entry.hint"),
                null, null, Tab.ENTRY.key(), false));
        List<String> sortedSaved = savedEntries.stream().sorted().toList();
        values.put(ENTRIES_FIELD, draft != null && draft.containsKey(ENTRIES_FIELD)
                ? draft.get(ENTRIES_FIELD) : sortedSaved);
    }

    private void parseEntries(
            String domainId,
            String policyId,
            Object raw,
            Set<String> knownIds,
            Set<String> existingIds,
            Set<String> detailEntryIds,
            List<ObjectGrant> out,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (raw == null) return;
        if (!(raw instanceof List<?> list)) {
            errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_value", copy.get("policy.error.selectionRequired")));
            return;
        }
        Set<String> seen = new LinkedHashSet<>();
        for (Object item : list) {
            if (!(item instanceof String value) || value.isBlank()) {
                errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_option",
                        copy.format("policy.error.unknownChoice", Map.of("value", Objects.toString(item, "")))));
                continue;
            }
            String entryId = value.trim();
            if (detailEntryIds.contains(entryId)
                    || (knownIds != null && !knownIds.contains(entryId) && !existingIds.contains(entryId))) {
                errors.add(fieldError("/" + ENTRIES_FIELD, "invalid_option",
                        copy.format("policy.error.unknownChoice", Map.of("value", entryId))));
                continue;
            }
            if (seen.add(entryId)) {
                out.add(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.ENTRY, entryId), Verb.ENTER, null));
            }
        }
    }

    // -------------------------------------------------------------------------
    // Two-tier object choice-matrix (none / use / edit)
    // -------------------------------------------------------------------------

    private void describeTwoTierMatrix(
            String fieldName,
            Kind kind,
            String label,
            PermissionPolicyGrantVocabulary.Tab tab,
            List<CatalogItem> catalog,
            Map<String, Set<Verb>> savedByTarget,
            Map<Verb, String> restrictions,
            JSONObject draft,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        JSONArray rows = new JSONArray();
        JSONObject savedValue = new JSONObject();
        Set<String> seen = new LinkedHashSet<>();

        for (CatalogItem item : catalog) {
            if (!seen.add(item.id())) continue;
            rows.add(matrixRow(item.id(), item.label(), item.description()));
            String tier = ladderTierFromVerbs(kind, savedByTarget.get(item.id()));
            if (!TIER_NONE.equals(tier)) savedValue.put(item.id(), tier);
        }
        for (Map.Entry<String, Set<Verb>> entry : savedByTarget.entrySet()) {
            if (seen.add(entry.getKey())) {
                rows.add(missingMatrixRow(kind, entry.getKey(), copy));
                String tier = ladderTierFromVerbs(kind, entry.getValue());
                if (!TIER_NONE.equals(tier)) savedValue.put(entry.getKey(), tier);
            }
        }

        JSONArray options = matrixOptions(OBJECT_TIER_VERBS, restrictions, copy);
        String notice = restrictionNotice(restrictedVerbs(matrixVerbs(OBJECT_TIER_VERBS), restrictions), copy);
        boolean readOnly = !matrixHasGrantableTier(OBJECT_TIER_VERBS, restrictions);
        JSONObject control = JSONObject.of(
                "kind", "choice-matrix",
                "presentation", "table",
                "rowHeader", label,
                "choiceHeader", copy.get("policy.matrix.accessHeader"),
                "options", options,
                "rows", rows);
        fields.add(field(
                "/" + fieldName, label, control, TIER_MAP_SCHEMA,
                false, readOnly, null, notice, null, null, tab.key(), false));
        values.put(fieldName, draft != null && draft.containsKey(fieldName) ? draft.get(fieldName) : savedValue);
    }

    private void parseTwoTierMatrix(
            String domainId,
            String policyId,
            Kind kind,
            String fieldName,
            Object raw,
            Map<Verb, String> restrictions,
            List<ObjectGrant> out,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (!(raw instanceof Map<?, ?> map)) {
            errors.add(fieldError("/" + fieldName, "invalid_value", copy.get("policy.error.objectRequired")));
            return;
        }
        for (Map.Entry<?, ?> entry : map.entrySet()) {
            String targetId = entry.getKey() instanceof String s ? s.trim() : "";
            String tier = entry.getValue() instanceof String s ? s : "";
            List<Verb> verbs = OBJECT_TIER_VERBS.get(tier);
            if (targetId.isEmpty() || verbs == null) {
                errors.add(fieldError("/" + fieldName, "invalid_option",
                        copy.format("policy.error.invalidTier", Map.of("field", targetId))));
                continue;
            }
            if (!tierAllowed(verbs, restrictions)) {
                errors.add(fieldError("/" + fieldName, "invalid_option",
                        restrictionNotice(restrictedVerbs(verbs, restrictions), copy)));
                continue;
            }
            for (Verb verb : verbs) {
                out.add(new ObjectGrant(policyId, new ObjectTarget(domainId, kind, targetId), verb, null));
            }
        }
    }

    static String grantLevelLabel(Kind kind, Set<Verb> verbs, GovernancePanelCopy copy) {
        return ObjectPermissionVocabulary.grantLevelLabel(kind, verbs, List.of(), copy);
    }

    private static String ladderTierFromVerbs(Kind kind, Set<Verb> verbs) {
        Verb highest = ObjectPermissionVocabulary.highestLevel(kind, verbs);
        return highest == null ? TIER_NONE : highest.name().toLowerCase(Locale.ROOT);
    }

    // -------------------------------------------------------------------------
    // Edit-only choice-matrix (none / edit): applications, workflows, write functions, actions
    // -------------------------------------------------------------------------

    private void describeEditMatrix(
            String fieldName,
            Kind kind,
            String label,
            PermissionPolicyGrantVocabulary.Tab tab,
            List<CatalogItem> catalog,
            Map<String, Set<Verb>> savedByTarget,
            Map<Verb, String> restrictions,
            JSONObject draft,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        JSONArray rows = new JSONArray();
        JSONObject savedValue = new JSONObject();
        Set<String> seen = new LinkedHashSet<>();

        for (CatalogItem item : catalog) {
            if (!seen.add(item.id())) continue;
            rows.add(matrixRow(item.id(), item.label(), item.description()));
            if (hasEdit(savedByTarget.get(item.id()))) savedValue.put(item.id(), TIER_EDIT);
        }
        for (Map.Entry<String, Set<Verb>> entry : savedByTarget.entrySet()) {
            if (seen.add(entry.getKey())) {
                rows.add(missingMatrixRow(kind, entry.getKey(), copy));
                savedValue.put(entry.getKey(), hasEdit(entry.getValue()) ? TIER_EDIT : TIER_NONE);
            }
        }

        JSONArray options = matrixOptions(EDIT_TIER_VERBS, restrictions, copy);
        String notice = restrictionNotice(restrictedVerbs(matrixVerbs(EDIT_TIER_VERBS), restrictions), copy);
        boolean readOnly = !matrixHasGrantableTier(EDIT_TIER_VERBS, restrictions);
        JSONObject control = JSONObject.of(
                "kind", "choice-matrix",
                "presentation", "table",
                "rowHeader", label,
                "choiceHeader", copy.get("policy.matrix.accessHeader"),
                "options", options,
                "rows", rows);
        // Leave readOnlyReason null so ObjectForm does not hoist a second edit-only banner
        // alongside the policy-wide values.grantRestrictionNotice alert.
        fields.add(field(
                "/" + fieldName, label, control, TIER_MAP_SCHEMA,
                false, readOnly, null, notice, null, null, tab.key(), false));
        values.put(fieldName, draft != null && draft.containsKey(fieldName) ? draft.get(fieldName) : savedValue);
    }

    private void parseEditMatrix(
            String domainId,
            String policyId,
            Kind kind,
            String fieldName,
            Object raw,
            Map<Verb, String> restrictions,
            List<ObjectGrant> out,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (!(raw instanceof Map<?, ?> map)) {
            errors.add(fieldError("/" + fieldName, "invalid_value", copy.get("policy.error.objectRequired")));
            return;
        }
        for (Map.Entry<?, ?> entry : map.entrySet()) {
            String targetId = entry.getKey() instanceof String s ? s.trim() : "";
            String tier = entry.getValue() instanceof String s ? s : "";
            List<Verb> verbs = EDIT_TIER_VERBS.get(tier);
            if (targetId.isEmpty() || verbs == null) {
                errors.add(fieldError("/" + fieldName, "invalid_option",
                        copy.format("policy.error.invalidTier", Map.of("field", targetId))));
                continue;
            }
            if (!tierAllowed(verbs, restrictions)) {
                errors.add(fieldError("/" + fieldName, "invalid_option",
                        restrictionNotice(restrictedVerbs(verbs, restrictions), copy)));
                continue;
            }
            for (Verb verb : verbs) {
                out.add(new ObjectGrant(policyId, new ObjectTarget(domainId, kind, targetId), verb, null));
            }
        }
    }

    private static boolean hasEdit(Set<Verb> verbs) {
        return verbs != null && verbs.contains(Verb.EDIT);
    }

    // -------------------------------------------------------------------------
    // Agents 3-tier atomic choice-matrix (none / use / use+view / use+view+edit)
    // -------------------------------------------------------------------------

    private void describeAgentMatrix(
            List<CatalogItem> catalog,
            Map<String, Set<Verb>> savedByTarget,
            Map<Verb, String> restrictions,
            JSONObject draft,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        JSONArray rows = new JSONArray();
        JSONObject savedValue = new JSONObject();
        Set<String> seen = new LinkedHashSet<>();

        for (CatalogItem item : catalog) {
            if (!seen.add(item.id())) continue;
            rows.add(matrixRow(item.id(), item.label(), item.description()));
            String tier = ladderTierFromVerbs(Kind.AGENT, savedByTarget.get(item.id()));
            if (!TIER_NONE.equals(tier)) savedValue.put(item.id(), tier);
        }
        for (Map.Entry<String, Set<Verb>> entry : savedByTarget.entrySet()) {
            if (seen.add(entry.getKey())) {
                rows.add(missingMatrixRow(Kind.AGENT, entry.getKey(), copy));
                String tier = ladderTierFromVerbs(Kind.AGENT, entry.getValue());
                if (!TIER_NONE.equals(tier)) savedValue.put(entry.getKey(), tier);
            }
        }

        JSONArray options = matrixOptions(AGENT_TIER_VERBS, restrictions, copy);
        String notice = restrictionNotice(restrictedVerbs(matrixVerbs(AGENT_TIER_VERBS), restrictions), copy);
        boolean readOnly = !matrixHasGrantableTier(AGENT_TIER_VERBS, restrictions);
        String help = notice != null ? notice : copy.get("policy.agentTier.help");
        JSONObject control = JSONObject.of(
                "kind", "choice-matrix",
                "presentation", "table",
                "rowHeader", copy.get("policy.field.agentGrants"),
                "choiceHeader", copy.get("policy.matrix.accessHeader"),
                "options", options,
                "rows", rows);
        fields.add(field(
                "/" + AGENTS_FIELD, copy.get("policy.field.agentGrants"), control, TIER_MAP_SCHEMA,
                false, readOnly, null, help, null, null,
                PermissionPolicyGrantVocabulary.Tab.OBJECT.key(), false));
        values.put(AGENTS_FIELD, draft != null && draft.containsKey(AGENTS_FIELD) ? draft.get(AGENTS_FIELD) : savedValue);
    }

    private void parseAgentMatrix(
            String domainId,
            String policyId,
            Object raw,
            Map<Verb, String> restrictions,
            List<ObjectGrant> out,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (!(raw instanceof Map<?, ?> map)) {
            errors.add(fieldError("/" + AGENTS_FIELD, "invalid_value", copy.get("policy.error.objectRequired")));
            return;
        }
        for (Map.Entry<?, ?> entry : map.entrySet()) {
            String agentId = entry.getKey() instanceof String s ? s.trim() : "";
            String tier = entry.getValue() instanceof String s ? s : "";
            List<Verb> verbs = AGENT_TIER_VERBS.get(tier);
            if (agentId.isEmpty() || verbs == null) {
                errors.add(fieldError("/" + AGENTS_FIELD, "invalid_option",
                        copy.format("policy.error.invalidTier", Map.of("field", agentId))));
                continue;
            }
            if (!tierAllowed(verbs, restrictions)) {
                errors.add(fieldError("/" + AGENTS_FIELD, "invalid_option",
                        restrictionNotice(restrictedVerbs(verbs, restrictions), copy)));
                continue;
            }
            ObjectTarget target = new ObjectTarget(domainId, Kind.AGENT, agentId);
            for (Verb verb : verbs) {
                out.add(new ObjectGrant(policyId, target, verb, null));
            }
        }
    }

    // -------------------------------------------------------------------------
    // Class-level create(kind): single checklist for all creatable object kinds
    // -------------------------------------------------------------------------

    private void describeCreateKinds(
            String fieldName,
            String label,
            PermissionPolicyGrantVocabulary.Tab tab,
            Set<String> offeredKinds,
            Set<String> savedCreateKinds,
            Map<Verb, String> restrictions,
            JSONObject draft,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        boolean readOnly = restrictions.containsKey(Verb.CREATE);
        String notice = readOnly ? restrictionNotice(List.of(Verb.CREATE), copy) : null;
        JSONArray options = new JSONArray();
        if (!readOnly) {
            for (String kindName : offeredKinds) {
                options.add(option(kindName, ObjectPermissionVocabulary.kindLabel(Kind.valueOf(kindName), copy)));
            }
        }
        JSONObject control = JSONObject.of(
                "kind", "select",
                "options", options,
                "multiple", true,
                "presentation", "checklist");
        fields.add(field(
                "/" + fieldName,
                label,
                control,
                STRING_ARRAY_SCHEMA,
                false, readOnly, null,
                readOnly ? notice : copy.get("policy.createKinds.help"),
                null, null, tab.key(), false));
        List<String> sortedSaved = savedCreateKinds.stream().sorted().toList();
        values.put(fieldName, draft != null && draft.containsKey(fieldName)
                ? draft.get(fieldName) : sortedSaved);
    }

    private void parseCreateKinds(
            String domainId,
            String policyId,
            String fieldName,
            Object raw,
            Map<Verb, String> restrictions,
            List<ObjectGrant> out,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (!(raw instanceof Collection<?> items)) {
            errors.add(fieldError("/" + fieldName, "invalid_value", copy.get("policy.error.selectionRequired")));
            return;
        }
        if (restrictions.containsKey(Verb.CREATE)) {
            if (!items.isEmpty()) {
                errors.add(fieldError("/" + fieldName, "invalid_option", restrictionNotice(List.of(Verb.CREATE), copy)));
            }
            return;
        }
        Set<String> allowed = PermissionPolicyGrantVocabulary.creationKinds();
        for (Object item : items) {
            if (!(item instanceof String kindName) || !allowed.contains(kindName)) {
                errors.add(fieldError("/" + fieldName, "invalid_option",
                        copy.format("policy.error.unknownChoice", Map.of("value", Objects.toString(item, "")))));
                continue;
            }
            out.add(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.valueOf(kindName), ""), Verb.CREATE, null));
        }
    }

    // -------------------------------------------------------------------------
    // Standalone Action execution grants with explicit GrantScope
    // -------------------------------------------------------------------------

    private void describeActionGrants(
            String domainId,
            List<ObjectGrant> savedActionGrants,
            Map<Verb, String> restrictions,
            JSONObject draft,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        JSONArray actionOptions = new JSONArray();
        for (CatalogItem item : actionCatalog(domainId)) {
            actionOptions.add(option(item.id(), item.label(), item.description(), null));
        }
        Set<String> knownActionIds = new LinkedHashSet<>();
        for (Object entry : actionOptions) knownActionIds.add(((JSONObject) entry).getString("value"));
        for (ObjectGrant grant : savedActionGrants) {
            String actionId = grant.target().id();
            if (knownActionIds.add(actionId)) {
                JSONObject missingOpt = option(
                        actionId,
                        actionId,
                        missingObjectDescription(Kind.ACTION, actionId, copy),
                        null);
                missingOpt.put("badge", copy.get("policy.object.missingBadge"));
                actionOptions.add(missingOpt);
            }
        }

        JSONArray scopeOptions = new JSONArray();
        for (GrantScope.Kind scopeKind : GrantScope.Kind.values()) {
            scopeOptions.add(option(scopeKind.name(), ObjectPermissionVocabulary.scopeKindLabel(scopeKind, copy)));
        }

        JSONArray itemFields = JSONArray.of(
                field("/actionId", copy.get("policy.action.colAction"), selectControl(actionOptions, false),
                        PanelFormFields.schema("string"), true, false, null, null, null, null, null, false),
                field("/scopeKind", copy.get("policy.action.colScope"), selectControl(scopeOptions, false),
                        PanelFormFields.schema("string"), true, false, null, null, null, GrantScope.Kind.all.name(), null, false),
                field("/className", copy.get("policy.action.colClass"), textControl(false, 128),
                        PanelFormFields.schema("string"), false, false, null,
                        copy.get("policy.action.classHint"), null, null, null, false),
                field("/field", copy.get("policy.action.colField"), textControl(false, 128),
                        PanelFormFields.schema("string"), false, false, null,
                        copy.get("policy.action.fieldHint"), null, null, null, false));

        JSONObject itemSchema = JSONObject.of(
                "type", "object",
                "properties", JSONObject.of(
                        "actionId", PanelFormFields.schema("string"),
                        "scopeKind", PanelFormFields.schema("string"),
                        "className", PanelFormFields.schema("string"),
                        "field", PanelFormFields.schema("string")),
                "required", JSONArray.of("actionId", "scopeKind"));

        JSONObject arrayControl = JSONObject.of(
                "kind", "object-array",
                "presentation", "table",
                "reorderable", false,
                "addLabel", copy.get("policy.action.addGrant"),
                "emptyText", copy.get("policy.action.empty"),
                "defaultItem", JSONObject.of("actionId", "", "scopeKind", GrantScope.Kind.all.name(), "className", "", "field", ""),
                "itemFields", itemFields);

        boolean readOnly = restrictions.containsKey(Verb.EXECUTE);
        String notice = readOnly ? restrictionNotice(List.of(Verb.EXECUTE), copy) : null;
        fields.add(field(
                "/" + ACTIONS_FIELD,
                copy.get("policy.field.actionGrants"),
                arrayControl,
                PanelFormFields.arraySchema(itemSchema),
                false, readOnly, null,
                readOnly ? notice : copy.get("policy.action.help"),
                null, null,
                PermissionPolicyGrantVocabulary.Tab.OBJECT.key(), false));

        JSONArray savedRows = new JSONArray();
        for (ObjectGrant grant : savedActionGrants) {
            GrantScope scope = grant.scope();
            savedRows.add(JSONObject.of(
                    "actionId", grant.target().id(),
                    "scopeKind", scope == null ? GrantScope.Kind.all.name() : scope.kind().name(),
                    "className", scope == null || scope.className() == null ? "" : scope.className(),
                    "field", scope == null || scope.field() == null ? "" : scope.field()));
        }
        values.put(ACTIONS_FIELD, draft != null && draft.containsKey(ACTIONS_FIELD) ? draft.get(ACTIONS_FIELD) : savedRows);
    }

    private void parseActionGrants(
            String domainId,
            String policyId,
            Object raw,
            Map<Verb, String> restrictions,
            List<ObjectGrant> out,
            List<ObjectNode> errors,
            GovernancePanelCopy copy) {
        if (!(raw instanceof Collection<?> items)) {
            errors.add(fieldError("/" + ACTIONS_FIELD, "invalid_value", copy.get("policy.error.selectionRequired")));
            return;
        }
        if (restrictions.containsKey(Verb.EXECUTE)) {
            if (!items.isEmpty()) {
                errors.add(fieldError("/" + ACTIONS_FIELD, "invalid_option", restrictionNotice(List.of(Verb.EXECUTE), copy)));
            }
            return;
        }
        Map<String, Object> rule = null;
        int idx = 0;
        for (Object item : items) {
            String rowPrefix = "/" + ACTIONS_FIELD + "/" + idx;
            idx++;
            if (!(item instanceof Map<?, ?> row)) {
                errors.add(fieldError(rowPrefix, "invalid_value", copy.get("policy.error.objectRequired")));
                continue;
            }
            String actionId = row.get("actionId") instanceof String s ? nonBlank(s) : null;
            String scopeKindRaw = row.get("scopeKind") instanceof String s ? nonBlank(s) : null;
            String className = row.get("className") instanceof String s ? nonBlank(s) : null;
            String fieldName = row.get("field") instanceof String s ? nonBlank(s) : null;

            if (actionId == null) {
                errors.add(fieldError(rowPrefix + "/actionId", "required", copy.get("policy.error.actionRequired")));
                continue;
            }
            Object[] actionRow = actionDao.queryById(actionId);
            if (actionRow == null || !(actionRow[0] instanceof Action action) || !Objects.equals(domainId, action.getDomainId())) {
                errors.add(fieldError(rowPrefix + "/actionId", "target_unavailable", copy.get("policy.error.actionNotFound")));
                continue;
            }
            GrantScope.Kind scopeKind;
            try {
                scopeKind = scopeKindRaw == null ? null : GrantScope.Kind.valueOf(scopeKindRaw);
            } catch (IllegalArgumentException e) {
                scopeKind = null;
            }
            if (scopeKind == null) {
                errors.add(fieldError(rowPrefix + "/scopeKind", "invalid_option", copy.get("policy.error.scopeInvalid")));
                continue;
            }

            GrantScope scope;
            if (scopeKind == GrantScope.Kind.all) {
                scope = GrantScope.ALL;
            } else {
                ActionTarget target = action.getTarget();
                if (target == null || nonBlank(target.className()) == null) {
                    errors.add(fieldError(rowPrefix + "/scopeKind", "invalid_option", copy.get("policy.error.actionNoTargetOnlyAll")));
                    continue;
                }
                String resolvedClass = className != null ? className : target.className();
                if (!Objects.equals(target.className(), resolvedClass)) {
                    errors.add(fieldError(rowPrefix + "/className", "invalid_option",
                            copy.format("policy.error.actionClassMismatch", Map.of("className", target.className()))));
                    continue;
                }
                if (fieldName == null) {
                    errors.add(fieldError(rowPrefix + "/field", "required", copy.get("policy.error.scopeFieldRequired")));
                    continue;
                }
                if (rule == null) rule = adminService.getJSONRule(domainId);
                try {
                    scope = new GrantScope(scopeKind, resolvedClass, fieldName);
                    scope.requireTarget(target, rule);
                } catch (IllegalArgumentException ex) {
                    errors.add(fieldError(rowPrefix + "/field", "invalid_option", ex.getMessage()));
                    continue;
                }
            }
            out.add(new ObjectGrant(policyId, new ObjectTarget(domainId, Kind.ACTION, actionId), Verb.EXECUTE, scope));
        }
    }

    // -------------------------------------------------------------------------
    // Catalog loaders & helpers
    // -------------------------------------------------------------------------

    /** How one management operation is named in the reader's language. */
    static String managementOperationLabel(ManagementOperations.Operation operation, GovernancePanelCopy copy) {
        return copy.getOrDefault("policy.op." + operation.id(), operation.name());
    }

    /**
     * What one granted object is called: the Workbench definition's name where the definition lives in Workbench, the
     * object's own name where this module holds it. An empty id is a class-level right (create), which names no object.
     */
    public String objectName(SubjectContext viewer, Kind kind, String id, JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        if (id == null || id.isEmpty()) return "";
        String domainId = viewer.identity().domainId();
        List<CatalogItem> catalog = switch (kind) {
            case PANEL -> catalogFromWorkbench(workbenchCatalog, "panels");
            case PROJECTION -> catalogFromWorkbench(workbenchCatalog, "projections");
            case COMPONENT -> catalogFromWorkbench(workbenchCatalog, "components");
            case AGENT -> agentCatalog(workbenchCatalog, copy);
            case APPLICATION -> applicationCatalog(domainId, copy);
            case ACTION -> actionCatalog(domainId);
            case METRIC -> metricCatalog(domainId);
            case READ_FUNCTION -> readFunctionCatalog(domainId);
            case WORKFLOW -> workflowCatalog(domainId);
            case WRITE_FUNCTION -> writeFunctionCatalog(domainId);
            case TRIGGER -> triggerCatalog(platformTasks.policyTargets(viewer));
            default -> List.of();
        };
        return catalog.stream().filter(item -> item.id().equals(id)).map(CatalogItem::label)
                .findFirst().orElseGet(() -> copy.format("policy.object.missingName", Map.of("id", id)));
    }

    private List<CatalogItem> applicationCatalog(String domainId, GovernancePanelCopy copy) {
        List<CatalogItem> items = new ArrayList<>();
        for (JSONObject application : applicationCatalog.all()) {
            String id = nonBlank(application.getString("id"));
            if (id == null || !Objects.equals(domainId, application.getString("domainId"))) continue;
            items.add(new CatalogItem(id, localizedName(application.getJSONObject("names"), id, copy), null));
        }
        return items.stream().sorted(Comparator.comparing(CatalogItem::label, String.CASE_INSENSITIVE_ORDER)).toList();
    }

    private List<CatalogItem> actionCatalog(String domainId) {
        if (actionDao == null) return List.of();
        List<Object[]> rows = actionDao.queryList(null, null, null, domainId);
        if (rows == null) return List.of();
        return rows.stream()
                .filter(row -> row != null && row.length > 0 && row[0] instanceof Action)
                .map(row -> (Action) row[0])
                .filter(a -> Action.STATUS_PUBLISHED.equals(a.getStatus()))
                .filter(a -> nonBlank(a.getId()) != null)
                .map(a -> new CatalogItem(a.getId(), nonBlank(a.getName()) != null ? a.getName() : a.getId(),
                        a.getTarget() != null && nonBlank(a.getTarget().className()) != null
                                ? a.getTarget().className() : null))
                .sorted(Comparator.comparing(CatalogItem::label, String.CASE_INSENSITIVE_ORDER))
                .toList();
    }

    private List<CatalogItem> metricCatalog(String domainId) {
        if (metricViewDao == null) return List.of();
        List<Object[]> rows = metricViewDao.queryList(null, null, null, domainId);
        if (rows == null) return List.of();
        return rows.stream()
                .filter(row -> row != null && row.length > 0 && row[0] instanceof MetricView)
                .map(row -> (MetricView) row[0])
                .filter(m -> nonBlank(m.getId()) != null)
                .map(m -> new CatalogItem(m.getId(), nonBlank(m.getName()) != null ? m.getName() : m.getId(), nonBlank(m.getDescription())))
                .sorted(Comparator.comparing(CatalogItem::label, String.CASE_INSENSITIVE_ORDER))
                .toList();
    }

    private List<CatalogItem> readFunctionCatalog(String domainId) {
        return functionCatalog(domainId, Function.OPERATION_READ);
    }

    private List<CatalogItem> writeFunctionCatalog(String domainId) {
        return functionCatalog(domainId, Function.OPERATION_WRITE);
    }

    private List<CatalogItem> functionCatalog(String domainId, String operation) {
        if (functionDao == null) return List.of();
        List<Function> rows = functionDao.queryList(operation, null, domainId);
        if (rows == null) return List.of();
        return rows.stream()
                .filter(f -> f != null && nonBlank(f.getId()) != null)
                .map(f -> new CatalogItem(f.getId(), nonBlank(f.getName()) != null ? f.getName() : f.getId(), nonBlank(f.getDescription())))
                .sorted(Comparator.comparing(CatalogItem::label, String.CASE_INSENSITIVE_ORDER))
                .toList();
    }

    private List<CatalogItem> workflowCatalog(String domainId) {
        if (workflowDao == null) return List.of();
        List<Workflow> rows = workflowDao.queryList(null, domainId);
        if (rows == null) return List.of();
        return rows.stream()
                .filter(w -> w != null && nonBlank(w.getId()) != null)
                .map(w -> new CatalogItem(w.getId(), nonBlank(w.getName()) != null ? w.getName() : w.getId(), nonBlank(w.getDescription())))
                .sorted(Comparator.comparing(CatalogItem::label, String.CASE_INSENSITIVE_ORDER))
                .toList();
    }

    private static List<CatalogItem> triggerCatalog(List<Trigger> tasks) {
        return tasks.stream()
                .map(t -> new CatalogItem(t.id(), t.definition().title(), t.definition().description()))
                .sorted(Comparator.comparing(CatalogItem::label, String.CASE_INSENSITIVE_ORDER))
                .toList();
    }

    private List<CatalogItem> agentCatalog(JSONObject workbenchCatalog, GovernancePanelCopy copy) {
        List<CatalogItem> items = new ArrayList<>(catalogFromWorkbench(workbenchCatalog, "agents"));
        boolean hasRetriever = items.stream().anyMatch(item -> OntologyAgentStore.RETRIEVER.equals(item.id()));
        if (!hasRetriever) {
            String locale = copy.tag();
            items.add(new CatalogItem(
                    OntologyAgentStore.RETRIEVER,
                    ontologyAgentLabels.localizedName(OntologyAgentStore.RETRIEVER, locale),
                    ontologyAgentLabels.localizedDescription(OntologyAgentStore.RETRIEVER, locale)));
        }
        return items;
    }

    private static List<CatalogItem> catalogFromWorkbench(JSONObject workbenchCatalog, String key) {
        if (workbenchCatalog == null) return List.of();
        JSONArray items = workbenchCatalog.getJSONArray(key);
        if (items == null) return List.of();
        List<CatalogItem> result = new ArrayList<>();
        for (Object raw : items) {
            if (!(raw instanceof Map<?, ?> map)) continue;
            String id = map.get("id") instanceof String s ? nonBlank(s) : null;
            if (id == null) continue;
            String label = map.get("label") instanceof String s && nonBlank(s) != null ? s.trim() : id;
            String description = map.get("description") instanceof String s ? nonBlank(s) : null;
            result.add(new CatalogItem(id, label, description));
        }
        return result;
    }

    private static JSONObject matrixRow(String key, String label, String description) {
        JSONObject row = JSONObject.of("key", key, "label", label, "disabled", false, "disabledReason", null);
        if (description != null && !description.isBlank()) row.put("description", description);
        return row;
    }

    private static JSONObject missingMatrixRow(Kind kind, String id, GovernancePanelCopy copy) {
        JSONObject row = matrixRow(id, id, missingObjectDescription(kind, id, copy));
        row.put("badge", copy.get("policy.object.missingBadge"));
        return row;
    }

    private static String missingObjectDescription(Kind kind, String id, GovernancePanelCopy copy) {
        return copy.format("policy.object.missingDescription", Map.of(
                "kind", PermissionPolicyGrantVocabulary.kindLabel(kind, copy),
                "id", id));
    }

    private static JSONObject preset(String label, List<String> values) {
        return JSONObject.of("label", label, "values", values);
    }

    private static String localizedName(JSONObject names, String fallback, GovernancePanelCopy copy) {
        if (names == null) return fallback;
        String localized = nonBlank(names.getString(copy.tag()));
        if (localized != null) return localized;
        String english = nonBlank(names.getString("en"));
        if (english != null) return english;
        for (Object value : names.values()) {
            if (value instanceof String s && !s.isBlank()) return s.trim();
        }
        return fallback;
    }

    private static String localizedMapName(Map<String, String> names, GovernancePanelCopy copy) {
        return names.getOrDefault(copy.tag(), names.getOrDefault("en", names.values().iterator().next()));
    }

    private static Map<String, List<Verb>> orderedTiers(Object... pairs) {
        Map<String, List<Verb>> tiers = new LinkedHashMap<>();
        for (int i = 0; i < pairs.length; i += 2) {
            @SuppressWarnings("unchecked")
            List<Verb> verbs = (List<Verb>) pairs[i + 1];
            tiers.put((String) pairs[i], verbs);
        }
        return Collections.unmodifiableMap(tiers);
    }

    private static Map<Verb, String> safeRestrictions(Map<Verb, String> restrictions) {
        return restrictions == null ? Map.of() : restrictions;
    }

    private static boolean tierAllowed(List<Verb> verbs, Map<Verb, String> restrictions) {
        return verbs.stream().noneMatch(restrictions::containsKey);
    }

    private static boolean matrixHasGrantableTier(Map<String, List<Verb>> tierVerbs, Map<Verb, String> restrictions) {
        return tierVerbs.entrySet().stream()
                .anyMatch(entry -> !TIER_NONE.equals(entry.getKey()) && tierAllowed(entry.getValue(), restrictions));
    }

    private static Set<Verb> matrixVerbs(Map<String, List<Verb>> tierVerbs) {
        Set<Verb> verbs = new LinkedHashSet<>();
        for (List<Verb> tier : tierVerbs.values()) {
            verbs.addAll(tier);
        }
        return verbs;
    }

    private static boolean fieldAcceptsGrants(String fieldName, Map<Verb, String> restrictions) {
        return switch (fieldName) {
            case PermissionPolicyGrantVocabulary.CREATE_KINDS_FIELD -> !restrictions.containsKey(Verb.CREATE);
            case ACTIONS_FIELD -> !restrictions.containsKey(Verb.EXECUTE);
            case APPLICATIONS_FIELD, ACTION_EDITS_FIELD, WORKFLOWS_FIELD, WRITE_FUNCTIONS_FIELD ->
                    matrixHasGrantableTier(EDIT_TIER_VERBS, restrictions);
            case AGENTS_FIELD -> matrixHasGrantableTier(AGENT_TIER_VERBS, restrictions);
            case PANELS_FIELD, PROJECTIONS_FIELD, COMPONENTS_FIELD, METRICS_FIELD, READ_FUNCTIONS_FIELD, TRIGGERS_FIELD ->
                    matrixHasGrantableTier(OBJECT_TIER_VERBS, restrictions);
            default -> false;
        };
    }

    private static List<Verb> restrictedVerbs(Collection<Verb> candidateVerbs, Map<Verb, String> restrictions) {
        if (restrictions.isEmpty() || candidateVerbs.isEmpty()) return List.of();
        List<Verb> result = new ArrayList<>();
        for (Verb verb : RESTRICTION_VERB_ORDER) {
            if (candidateVerbs.contains(verb) && restrictions.containsKey(verb)) {
                result.add(verb);
            }
        }
        return result;
    }

    private static String restrictionNotice(Collection<Verb> restricted, GovernancePanelCopy copy) {
        if (restricted == null || restricted.isEmpty()) return null;
        String separator = copy.get("policy.objectGrant.verbSeparator");
        String verbsText = restricted.stream()
                .map(verb -> ObjectPermissionVocabulary.verbLabel(verb, copy))
                .collect(Collectors.joining(separator));
        return copy.format("policy.objectGrant.restrictionNotice", Map.of("verbs", verbsText));
    }

    private static JSONArray matrixOptions(
            Map<String, List<Verb>> tierVerbs,
            Map<Verb, String> restrictions,
            GovernancePanelCopy copy) {
        JSONArray options = new JSONArray();
        for (Map.Entry<String, List<Verb>> entry : tierVerbs.entrySet()) {
            if (!tierAllowed(entry.getValue(), restrictions)) continue;
            options.add(option(entry.getKey(), tierLabel(entry.getKey(), copy)));
        }
        return options;
    }

    private static String tierLabel(String tier, GovernancePanelCopy copy) {
        return switch (tier) {
            case TIER_USE -> ObjectPermissionVocabulary.verbLabel(Verb.USE, copy);
            case TIER_VIEW -> ObjectPermissionVocabulary.verbLabel(Verb.VIEW, copy);
            case TIER_EDIT -> ObjectPermissionVocabulary.verbLabel(Verb.EDIT, copy);
            default -> copy.get("objectPerm.none");
        };
    }
}
