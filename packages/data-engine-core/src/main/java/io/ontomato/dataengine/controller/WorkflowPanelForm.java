package io.ontomato.dataengine.controller;

import static com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue;
import static io.ontomato.dataengine.bean.action.Action.STATUS_PUBLISHED;
import static io.ontomato.dataengine.bean.workflow.StepActorPolicy.MODE_AGENT;
import static io.ontomato.dataengine.bean.workflow.StepActorPolicy.MODE_NONE;
import static io.ontomato.dataengine.bean.workflow.StepActorPolicy.MODE_RULE;
import static io.ontomato.dataengine.bean.workflow.WorkflowStep.ACTION_TYPE_APPROVE;
import static io.ontomato.dataengine.bean.workflow.WorkflowStep.ACTION_TYPE_EXECUTE;
import static io.ontomato.dataengine.bean.workflow.WorkflowStep.INVOCATION_AUTOMATIC;
import static io.ontomato.dataengine.bean.workflow.WorkflowStep.INVOCATION_MANUAL;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.workflow.GrantScope;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.bean.workflow.WorkflowStep;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.PanelFormFields;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

public final class WorkflowPanelForm {
    public static final int NAME_MAX_LENGTH = 255;
    public static final int RUN_CLASS_NAME_MAX_LENGTH = 255;
    private static final String FIXED = "fixed";
    private static final String DRAFT_07 = "http://json-schema.org/draft-07/schema#";
    private static final List<String> SCOPES = Arrays.stream(GrantScope.Kind.values()).map(Enum::name).toList();
    private static final List<String> INVOCATIONS = List.of(INVOCATION_MANUAL, INVOCATION_AUTOMATIC, FIXED);
    private static final List<String> POLICY_MODES = List.of(MODE_NONE, MODE_RULE, MODE_AGENT);
    private static final List<String> CONTRACT_FIELDS = List.of(
            "className", "idField", "stepField", "statusField", "orgField", "initiatorField",
            "assigneeField", "workflowRefField");
    private static final List<String> POLICY_TEXT_FIELDS = List.of(
            "metricViewId", "metricRevision", "principalField", "executionPrincipalId", "agentId", "instruction");
    private static final List<String> POLICY_OBJECT_FIELDS = List.of("parameters", "parameterBindings", "valueMap");

    private final LangService langService;
    private final String locale;
    private final boolean readOnly;

    private WorkflowPanelForm(LangService langService, String locale, boolean readOnly) {
        this.langService = langService;
        this.locale = locale;
        this.readOnly = readOnly;
    }

    public static JSONObject describe(LangService langService, String locale, JSONObject facts, Workflow workflow,
                               Map<String, Object> values) {
        boolean readOnly = workflow != null;
        JSONObject current;
        if (readOnly) {
            current = detailValues(workflow);
        } else {
            current = values == null
                    ? JSONObject.of("name", "", "description", "", "runClassName", null, "runContract", null,
                            "steps", new JSONArray())
                    : new JSONObject(values);
        }
        var form = new WorkflowPanelForm(langService, locale, readOnly);
        return JSONObject.of("fields", form.fields(facts, current), "values", current, "errors", new JSONArray(),
                "save", JSONObject.of("method", "POST", "path", "/workflow/save", "bodySchema", saveBodySchema()));
    }

    /** Translate panel form values to the definition accepted by the workflow write endpoint. */
    static JSONObject definitionForSave(JSONObject values) {
        var definition = new JSONObject();
        String name = trim(text(values, "name", ""));
        requireInput(!name.isEmpty(), "/name", "nameRequired");
        definition.put("name", name);
        if (values.containsKey("id")) {
            requireInput(!input(values, "id", String.class, false, "").isEmpty(), "/id", "invalid");
            definition.put("id", values.get("id"));
        }
        for (String field : List.of("description", "runClassName")) {
            if (values.containsKey(field)) definition.put(field, text(values, field, ""));
        }
        for (String field : List.of("temporary", "caseFormSchema", "runContract")) {
            Class<?> type = "temporary".equals(field) ? Boolean.class : Map.class;
            if (values.containsKey(field)) definition.put(field, input(values, field, type, true, ""));
        }
        var contract = definition.getJSONObject("runContract");
        if (contract != null) {
            for (String field : CONTRACT_FIELDS) text(contract, field, "/runContract");
            List<?> open = input(contract, "statusOpen", List.class, true, "/runContract");
            if (open != null) requireInput(open.stream().allMatch(String.class::isInstance), "/runContract/statusOpen", "invalid");
            String className = contract.getString("className");
            if (className != null) definition.put("runClassName", className);
        }

        var steps = new ArrayList<JSONObject>();
        List<?> submitted = values.containsKey("steps") ? input(values, "steps", List.class, false, "") : List.of();
        for (int index = 0; index < submitted.size(); index++) {
            Object item = submitted.get(index);
            String path = "/steps/" + index;
            requireInput(item instanceof Map<?, ?>, path, "objectRequired");
            var step = new JSONObject((Map<String, Object>) item);
            for (String field : List.of("name", "roleCode", "actionId")) text(step, field, path);
            choice(step, "scope", SCOPES, true, path);
            input(step, "caseScoped", Boolean.class, true, path);
            var stepNo = input(step, "stepNo", Number.class, true, path);
            requireInput(stepNo == null || (stepNo.doubleValue() > 0 && stepNo.doubleValue() % 1 == 0), path + "/stepNo", "invalid");
            String invocation = step.containsKey("invocationChoice")
                    ? choice(step, "invocationChoice", INVOCATIONS, false, path) : INVOCATION_MANUAL;
            var policy = (Map<String, Object>) input(step, "actorPolicy", Map.class, true, path);
            String policyPath = path + "/actorPolicy";
            String mode = policy == null ? null : choice(policy, "mode", POLICY_MODES, true, policyPath);
            if (policy != null) for (String field : POLICY_TEXT_FIELDS) text(policy, field, policyPath);
            if (trim(step.getString("roleCode")).isEmpty() && trim(step.getString("actionId")).isEmpty()) continue;

            step.remove("invocationChoice");
            step.put("stepNo", stepNo == null ? steps.size() + 1 : stepNo);
            step.put("actionType", FIXED.equals(invocation) ? ACTION_TYPE_EXECUTE : ACTION_TYPE_APPROVE);
            step.put("invocationMode", FIXED.equals(invocation) ? INVOCATION_MANUAL : invocation);
            step.put("caseScoped", Boolean.TRUE.equals(step.get("caseScoped")));
            step.put("actorPolicy", definitionPolicy(mode, policy, policyPath));
            steps.add(step);
        }
        definition.put("steps", steps);
        return definition;
    }

    private static JSONObject definitionPolicy(String mode, Map<String, Object> policy, String path) {
        if (mode == null || MODE_NONE.equals(mode)) return JSONObject.of("mode", MODE_NONE);
        var result = JSONObject.of("mode", mode);
        String principal = trim((String) policy.get("executionPrincipalId"));
        if (!principal.isEmpty()) result.put("executionPrincipalId", principal);
        if (MODE_RULE.equals(mode)) {
            for (String field : List.of("metricViewId", "metricRevision")) putTrimmed(result, policy, field);
            String principalField = trim((String) policy.get("principalField"));
            result.put("principalField", principalField.isEmpty() ? "principal" : principalField);
            for (String field : POLICY_OBJECT_FIELDS) {
                Object object = input(policy, field, Map.class, true, path);
                result.put(field, object == null ? Map.of() : object);
            }
        } else {
            for (String field : List.of("agentId", "instruction")) putTrimmed(result, policy, field);
        }
        return result;
    }

    private static void putTrimmed(JSONObject result, Map<String, Object> policy, String field) {
        String value = (String) policy.get(field);
        if (value != null) result.put(field, trim(value));
    }

    private static String text(Map<String, Object> owner, String field, String path) {
        return input(owner, field, String.class, true, path);
    }

    private static String choice(Map<String, Object> owner, String field, List<String> options, boolean nullable, String path) {
        String value = input(owner, field, String.class, nullable, path);
        requireInput(value == null || options.contains(value), path + "/" + field, "invalid");
        return value;
    }

    private static <T> T input(Map<String, Object> owner, String field, Class<T> type, boolean nullable, String path) {
        Object value = owner.get(field);
        requireInput(type.isInstance(value) || (nullable && value == null), path + "/" + field,
                type == Map.class ? "objectRequired" : "invalid");
        return type.cast(value);
    }

    private static void requireInput(boolean valid, String path, String reason) {
        if (!valid) throw new ResponseStatusException(HttpStatus.BAD_REQUEST, WorkflowPanelOperations.formError(reason, path));
    }

    private static String trim(String value) {
        return value == null ? "" : value.replaceAll("^[\\s\\p{Z}\\uFEFF]+|[\\s\\p{Z}\\uFEFF]+\\z", "");
    }

    private JSONArray fields(JSONObject facts, JSONObject values) {
        JSONObject invocation = field("invocationChoice", "invocationChoice", choices("invocation", INVOCATIONS),
                enumSchema(INVOCATIONS), false, null, true);
        if (values.get("steps") instanceof List<?> steps && steps.stream().anyMatch(step ->
                step instanceof Map<?, ?> item && INVOCATION_AUTOMATIC.equals(item.get("invocationChoice")))) {
            invocation.put("warning", text("automaticReserved"));
        }

        JSONObject action = PanelFormFields.select(actionOptions(facts.getJSONArray("actions")));
        action.put("allowCreate", true);
        JSONArray itemFields = JSONArray.of(
                textField("name", "stepName"),
                textField("roleCode", "roleCode"),
                field("actionId", "actionName", action, optional(nullableType("string")), false, null, false),
                field("scope", choices("scope", SCOPES), enumSchema(SCOPES)),
                invocation,
                policyField(facts.getJSONArray("subjects")));
        JSONObject defaultStep = JSONObject.of("name", "", "roleCode", "", "actionId", "", "scope", "all",
                "invocationChoice", INVOCATION_MANUAL, "actorPolicy", JSONObject.of("mode", MODE_NONE));

        JSONArray contractFields = new JSONArray();
        for (String name : CONTRACT_FIELDS) {
            contractFields.add("className".equals(name)
                    ? textField(name, name, RUN_CLASS_NAME_MAX_LENGTH)
                    : textField(name, name));
        }
        contractFields.add(field("statusOpen", PanelFormFields.stringArray(), optional(statusOpenSchema())));
        JSONObject contract = PanelFormFields.object(contractFields,
                JSONObject.of("className", "", "statusOpen", new JSONArray()));

        return JSONArray.of(
                field("name", "name", PanelFormFields.text(false, text("namePlaceholder"), NAME_MAX_LENGTH),
                        nonemptyText(NAME_MAX_LENGTH), true, null, false),
                field("description", multiline(2), optional(nullableType("string"))),
                field("runContract", contract, optional(nullable(contractSchema(
                        nullableStringWithMax(RUN_CLASS_NAME_MAX_LENGTH), "#/anyOf/1/anyOf/0/properties/className")))),
                field("steps", PanelFormFields.objectArray(itemFields, defaultStep, null),
                        stepsSchema(nullableType("string"), "#/items/properties/name")));
    }

    private JSONObject policyField(JSONArray subjects) {
        JSONObject rulePrincipalControl = PanelFormFields.select(subjectOptions(subjects));
        rulePrincipalControl.put("allowCreate", true);
        rulePrincipalControl.put("placeholder", text("systemPrincipal"));
        JSONObject rulePrincipal = field("executionPrincipalId", "executionPrincipalId", rulePrincipalControl,
                optional(nullableType("string")), false, text("executionPrincipalHelp"), false);

        JSONObject agentPrincipalControl = PanelFormFields.select(subjectOptions(subjects));
        agentPrincipalControl.put("allowCreate", true);
        JSONObject agentPrincipal = field("executionPrincipalId", "executionPrincipalId", agentPrincipalControl,
                nonemptyText(), true, text("executionPrincipalHelp"), false);

        JSONArray rule = JSONArray.of(textField("metricViewId", "metricViewId"),
                textField("metricRevision", "metricRevision"), textField("principalField", "principalField"), rulePrincipal);
        for (String name : POLICY_OBJECT_FIELDS)
            rule.add(field(name, PanelFormFields.code("json"), jsonObjectSchema("#/additionalProperties")));
        JSONArray agent = JSONArray.of(agentPrincipal, textField("agentId", "agentId"),
                field("instruction", multiline(3), optional(nullableType("string"))));
        JSONObject mode = field("mode", "policyMode", choices("policy", POLICY_MODES),
                enumSchema(POLICY_MODES), false, null, false);
        JSONObject control = PanelFormFields.object(JSONArray.of(mode), JSONObject.of("mode", MODE_NONE), "/mode",
                JSONObject.of(MODE_NONE, new JSONArray(), MODE_RULE, rule, MODE_AGENT, agent));
        return field("actorPolicy", "actorPolicy", control,
                actorPolicySchema(nullableType("string"), "#/properties/metricViewId"), true, null, false);
    }

    private JSONObject textField(String name, String label) {
        return field(name, label, PanelFormFields.text(false), optional(nullableType("string")), false, null, false);
    }

    private JSONObject textField(String name, String label, int maxLength) {
        return field(name, label, PanelFormFields.text(false, maxLength),
                optional(nullableStringWithMax(maxLength)), false, null, false);
    }

    public static void requireValidLengths(Workflow workflow, String lang, LangService langService) {
        if (workflow == null) return;
        PanelFormFields.requireMaxLength(
                workflow.getName(), NAME_MAX_LENGTH, "WORKFLOW_NAME_TOO_LONG", "/name", langService, lang);
        PanelFormFields.requireMaxLength(
                workflow.getRunClassName(), RUN_CLASS_NAME_MAX_LENGTH,
                "WORKFLOW_RUN_CLASS_NAME_TOO_LONG", "/runContract/className", langService, lang);
    }

    private JSONObject field(String name, JSONObject control, JSONObject valueSchema) {
        return field(name, name, control, valueSchema, false, null, false);
    }

    private JSONObject field(String name, String label, JSONObject control, JSONObject valueSchema, boolean required,
                             String help, boolean refreshOnChange) {
        JSONObject result = PanelFormFields.field("/" + name, text("fields." + label), control, draft07(valueSchema),
                required, readOnly, null, help, refreshOnChange);
        result.put("help", help);
        return result;
    }

    private String text(String key) {
        return langService.get(locale, "panels.workflow." + key);
    }

    private JSONObject choices(String group, List<String> names) {
        JSONArray options = new JSONArray();
        for (String name : names) options.add(PanelFormFields.option(name, text(group + "." + name)));
        return PanelFormFields.select(options);
    }

    private static JSONObject multiline(int rows) {
        JSONObject control = PanelFormFields.text(true);
        control.put("rows", rows);
        return control;
    }

    private static JSONArray actionOptions(JSONArray actions) {
        JSONArray options = new JSONArray();
        for (int i = 0; i < actions.size(); i++) {
            JSONObject action = actions.getJSONObject(i);
            String id = action.getString("id");
            String status = action.getString("status");
            if (id != null && !id.isEmpty() && (status == null || status.isEmpty() || STATUS_PUBLISHED.equals(status)))
                options.add(PanelFormFields.option(id, action.getString("name")));
        }
        return options;
    }

    private static JSONArray subjectOptions(JSONArray subjects) {
        JSONArray options = new JSONArray();
        for (int i = 0; i < subjects.size(); i++) {
            JSONObject subject = subjects.getJSONObject(i);
            String id = subject.getString("id");
            String login = orIfEmpty(subject.getString("loginCode"), id);
            String name = orIfEmpty(subject.getString("displayName"), login);
            options.add(PanelFormFields.option(id, name + " (" + login + ")"));
        }
        return options;
    }

    private static String orIfEmpty(String value, String fallback) {
        return value == null || value.isEmpty() ? fallback : value;
    }

    private static JSONObject detailValues(Workflow workflow) {
        JSONObject contract = JSONObject.from(workflow.getRunContract(), WriteMapNullValue);
        if (contract != null && contract.get("statusOpen") == null) contract.put("statusOpen", new JSONArray());
        JSONArray steps = new JSONArray();
        if (workflow.getSteps() != null)
            for (WorkflowStep step : workflow.getSteps()) steps.add(stepValues(step));
        return JSONObject.of("id", workflow.getId(), "name", workflow.getName(),
                "description", Objects.requireNonNullElse(workflow.getDescription(), ""),
                "runClassName", workflow.getRunClassName(), "runContract", contract, "temporary", workflow.getTemporary(),
                "caseFormSchema", workflow.getCaseFormSchema(), "steps", steps);
    }

    private static JSONObject stepValues(WorkflowStep step) {
        JSONObject policy = step.getActorPolicy() == null ? new JSONObject()
                : JSONObject.from(step.getActorPolicy(), WriteMapNullValue);
        String mode = Objects.requireNonNullElse(policy.getString("mode"), MODE_NONE);
        policy.put("mode", mode);
        if (MODE_RULE.equals(mode))
            for (String name : POLICY_OBJECT_FIELDS)
                if (policy.get(name) == null) policy.put(name, new JSONObject());
        String invocation = ACTION_TYPE_EXECUTE.equals(step.getActionType()) ? FIXED
                : Objects.requireNonNullElse(step.getInvocationMode(), INVOCATION_MANUAL);
        return JSONObject.of(
                "stepNo", step.getStepNo(), "name", step.getName(), "roleCode", step.getRoleCode(),
                "actionId", step.getActionId(), "scope", step.getScope() == null ? null : step.getScope().name(),
                "description", step.getDescription(), "inputBindings", step.getInputBindings(), "locked", step.getLocked(),
                "invocationChoice", invocation, "caseScoped", Boolean.TRUE.equals(step.getCaseScoped()), "actorPolicy", policy);
    }

    // These are the standalone draft-07 field schemas and the save body schema exposed to form consumers.
    private static JSONObject saveBodySchema() {
        String descriptionRef = "#/properties/description";
        JSONObject steps = stepsSchema(ref(descriptionRef), descriptionRef);
        steps.put("default", new JSONArray());
        JSONObject properties = JSONObject.of(
                "name", nonemptyText(NAME_MAX_LENGTH),
                "description", nullableType("string"),
                "runClassName", nullableStringWithMax(RUN_CLASS_NAME_MAX_LENGTH),
                "runContract", nullable(contractSchema(nullableStringWithMax(RUN_CLASS_NAME_MAX_LENGTH), descriptionRef)),
                "temporary", nullableType("boolean"),
                "caseFormSchema", nullable(jsonObjectSchema("#/properties/caseFormSchema/anyOf/0/additionalProperties")),
                "id", nonemptyText(),
                "steps", steps);
        JSONObject schema = objectSchema(properties, false);
        schema.put("required", JSONArray.of("name"));
        return draft07(schema);
    }

    private static JSONObject contractSchema(JSONObject className, String textRef) {
        JSONObject properties = JSONObject.of("className", className);
        for (String name : CONTRACT_FIELDS.subList(1, CONTRACT_FIELDS.size())) properties.put(name, ref(textRef));
        properties.put("statusOpen", statusOpenSchema());
        return objectSchema(properties, true);
    }

    private static JSONObject statusOpenSchema() {
        return nullable(PanelFormFields.arraySchema(PanelFormFields.schema("string")));
    }

    private static JSONObject stepsSchema(JSONObject nameSchema, String textRef) {
        JSONObject invocation = enumSchema(INVOCATIONS);
        invocation.put("default", INVOCATION_MANUAL);
        JSONObject properties = JSONObject.of(
                "stepNo", nullable(JSONObject.of("type", "integer", "exclusiveMinimum", 0)),
                "name", nameSchema,
                "roleCode", ref(textRef),
                "actionId", ref(textRef),
                "scope", nullable(enumSchema(SCOPES)),
                "caseScoped", nullableType("boolean"),
                "actorPolicy", nullable(actorPolicySchema(ref(textRef), textRef)),
                "invocationChoice", invocation);
        return PanelFormFields.arraySchema(objectSchema(properties, true));
    }

    private static JSONObject actorPolicySchema(JSONObject metricViewId, String textRef) {
        JSONObject properties = JSONObject.of("mode", nullable(enumSchema(POLICY_MODES)), "metricViewId", metricViewId);
        for (String name : POLICY_TEXT_FIELDS.subList(1, POLICY_TEXT_FIELDS.size())) properties.put(name, ref(textRef));
        return objectSchema(properties, true);
    }

    private static JSONObject jsonObjectSchema(String valueRef) {
        return JSONObject.of("type", "object", "additionalProperties", JSONObject.of("anyOf", JSONArray.of(
                PanelFormFields.schema("null"), PanelFormFields.schema("boolean"), PanelFormFields.schema("number"),
                PanelFormFields.schema("string"), PanelFormFields.arraySchema(ref(valueRef)),
                JSONObject.of("type", "object", "additionalProperties", ref(valueRef)))));
    }

    private static JSONObject objectSchema(JSONObject properties, boolean additionalProperties) {
        return JSONObject.of("type", "object", "properties", properties, "additionalProperties", additionalProperties);
    }

    private static JSONObject enumSchema(List<String> values) {
        return JSONObject.of("type", "string", "enum", values);
    }

    private static JSONObject nonemptyText() {
        return JSONObject.of("type", "string", "minLength", 1);
    }

    private static JSONObject nonemptyText(int maxLength) {
        return JSONObject.of("type", "string", "minLength", 1, "maxLength", maxLength);
    }

    private static JSONObject nullableStringWithMax(int maxLength) {
        return JSONObject.of("type", JSONArray.of("string", "null"), "maxLength", maxLength);
    }

    private static JSONObject nullableType(String type) {
        return JSONObject.of("type", JSONArray.of(type, "null"));
    }

    private static JSONObject nullable(JSONObject schema) {
        return JSONObject.of("anyOf", JSONArray.of(schema, PanelFormFields.schema("null")));
    }

    private static JSONObject optional(JSONObject schema) {
        return JSONObject.of("anyOf", JSONArray.of(JSONObject.of("not", new JSONObject()), schema));
    }

    private static JSONObject ref(String path) {
        return JSONObject.of("$ref", path);
    }

    private static JSONObject draft07(JSONObject schema) {
        schema.put("$schema", DRAFT_07);
        return schema;
    }
}
