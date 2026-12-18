package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.fieldError;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.nonBlank;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.option;
import static io.ontomato.dataengine.service.sys.panel.PermissionPolicyGovernancePanelSvc.formField;
import static io.ontomato.dataengine.service.sys.panel.PermissionPolicyGovernancePanelSvc.invalidForm;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.OntologyModelService;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeCatalog.Parameter;
import io.ontomato.dataengine.util.DslUtil;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Component;

@Component
@RequiredArgsConstructor
class PermissionPolicyDataForm {
    private static final String DATA = "dataPermissions";
    private static final String MATRIX = "fieldPermissions";
    private static final String ROW = "rowPermission";
    private static final String DATA_PATH = "/" + DATA;
    private static final JSONObject OBJECT_SCHEMA = PanelFormFields.schema("object");
    private static final JSONObject TEXT_SCHEMA = PanelFormFields.schema("string");

    private final PostPermissionSvc postPermissionSvc;
    private final AdminService adminService;
    private final UserSvc userSvc;

    private record MatrixRow(String key, String label, String badge, boolean readOnly) {}
    private record ClassFields(String label, String primaryKey, List<MatrixRow> rows, JSONArray variables) {}

    record RuleChange(String path, SysDataPermission rule, List<String> deleteIds) {}

    void describe(
            String domainId,
            String postId,
            boolean fullData,
            JSONObject draft,
            GovernancePanelCopy copy,
            JSONArray fields,
            JSONObject values) {
        values.put("fullData", fullData);
        fields.add(PanelFormFields.field("/fullData", copy.get("policy.wildcard.businessData"),
                JSONObject.of("kind", "switch"), PanelFormFields.schema("boolean"),
                false, false, null, null, true));
        if (fullData) {
            values.put(DATA, new JSONObject());
            values.put("dataClassSummaries", new JSONArray());
            fields.add(PanelFormFields.field(DATA_PATH, copy.get("policy.field.dataRuleCount"),
                    PanelFormFields.hidden(), OBJECT_SCHEMA, true,
                    true, copy.get("policy.readonly.fullData"), null, false));
            return;
        }
        var catalog = userSvc.getPermissionAttributeCatalog(domainId);
        JSONObject account = JSONObject.of(
                "label", copy.get("policy.variable.account"),
                "items", parameters(catalog.account(), "policy.variable.account.", copy));
        JSONObject custom = JSONObject.of(
                "label", copy.get("policy.variable.custom"),
                "items", parameters(catalog.custom(), null, copy),
                "emptyHint", copy.get("policy.variable.customEmpty"));
        JSONObject org = JSONObject.of(
                "label", copy.get("policy.variable.org"),
                "items", parameters(catalog.org(), "policy.variable.org.", copy));
        JSONObject derived = catalog.derived().isEmpty() ? null : JSONObject.of(
                "label", copy.get("policy.variable.derived"),
                "items", derivedParameters(catalog.derived(), copy));

        Map<String, List<SysDataPermission>> saved = savedRules(domainId, postId);
        JSONArray classes = new JSONArray();
        JSONObject classValues = new JSONObject();
        JSONArray summaries = new JSONArray();
        for (var entry : classes(domainId, copy).entrySet()) {
            String className = entry.getKey();
            ClassFields type = entry.getValue();
            List<SysDataPermission> classRules = saved.getOrDefault(className, List.of());
            JSONObject matrix = savedMatrix(classRules);
            String rowText = savedRow(classRules);
            boolean configured = matrix.values().stream().anyMatch(value -> !Objects.equals(value, 0))
                    || !rowText.isBlank();
            if (configured) {
                summaries.add(JSONObject.of("className", className, "visibleFieldCount", visibleFieldCount(matrix)));
            }
            boolean inDraft = draft != null && draft.containsKey(className);
            if (configured || inDraft) {
                for (MatrixRow row : type.rows()) matrix.putIfAbsent(row.key(), 0);
                JSONObject classValue = JSONObject.of(MATRIX, matrix, ROW, rowText);
                if (inDraft && draft.get(className) instanceof Map<?, ?> classDraft) {
                    if (classDraft.containsKey(MATRIX)) {
                        matrix = classDraft.get(MATRIX) instanceof Map<?, ?>
                                ? JSON.parseObject(JSON.toJSONString(classDraft.get(MATRIX)))
                                : new JSONObject();
                        for (MatrixRow row : type.rows()) matrix.putIfAbsent(row.key(), 0);
                        classValue.put(MATRIX, matrix);
                    }
                    if (classDraft.containsKey(ROW)) classValue.put(ROW, classDraft.get(ROW));
                }
                syncPrimaryKeyDisplay(matrix, type.primaryKey());
                classValues.put(className, classValue);
            }
            JSONArray variables = JSONArray.of(account, custom);
            if (derived != null) variables.add(derived);
            variables.add(org);
            variables.add(JSONObject.of("label", copy.get("policy.variable.object"), "items", type.variables()));
            JSONObject rowControl = JSONObject.of("kind", "text", "multiline", true, "rows", 10, "variables", variables);
            JSONObject matrixControl = JSONObject.of("kind", "choice-matrix",
                    "options", JSONArray.of(option(0, copy.get("policy.level.none")),
                            option(1, copy.get("policy.level.visible")), option(2, copy.get("policy.level.groupOnly"))),
                    "rows", matrixRows(type.rows(), copy));
            JSONArray children = JSONArray.of(
                    formField("/" + MATRIX, copy.get("policy.field.fieldPermissions"), matrixControl, OBJECT_SCHEMA, true),
                    formField("/" + ROW, copy.get("policy.field.rowPermission"), rowControl, TEXT_SCHEMA, false));
            JSONObject classField = formField("/" + PanelFormFields.pointer(className), type.label(),
                    PanelFormFields.object(children, null), OBJECT_SCHEMA, true);
            classField.put("help", className);
            classes.add(classField);
        }
        values.put(DATA, classValues);
        values.put("dataClassSummaries", summaries);
        JSONObject dataControl = classes.isEmpty() ? PanelFormFields.hidden() : PanelFormFields.object(classes, null);
        fields.add(formField(DATA_PATH, copy.get("policy.field.dataRuleCount"),
                dataControl, OBJECT_SCHEMA, true));
    }


    /** Unconfigured business-data classes for the add-class picker, evaluated against the effective form draft. */
    JSONArray dataClassCandidates(String domainId, String postId, JSONObject draft, String keyword, GovernancePanelCopy copy) {
        Map<String, List<SysDataPermission>> saved = savedRules(domainId, postId);
        String needle = keyword == null ? "" : keyword.trim().toLowerCase(Locale.ROOT);
        JSONArray options = new JSONArray();
        for (var entry : classes(domainId, copy).entrySet()) {
            String className = entry.getKey();
            ClassFields type = entry.getValue();
            List<SysDataPermission> classRules = saved.getOrDefault(className, List.of());
            JSONObject matrix = savedMatrix(classRules);
            String row = savedRow(classRules);
            boolean inDraft = draft != null && draft.containsKey(className);
            if (inDraft && draft.get(className) instanceof Map<?, ?> classDraft) {
                if (classDraft.containsKey(MATRIX)) {
                    matrix = classDraft.get(MATRIX) instanceof Map<?, ?>
                            ? JSON.parseObject(JSON.toJSONString(classDraft.get(MATRIX)))
                            : new JSONObject();
                }
                if (classDraft.containsKey(ROW)) row = Objects.toString(classDraft.get(ROW), "");
            }
            boolean configured = matrix.values().stream().anyMatch(value -> !Objects.equals(value, 0)) || !row.isBlank();
            if (configured || inDraft) continue;
            String label = type.label();
            if (!needle.isEmpty()
                    && !className.toLowerCase(Locale.ROOT).contains(needle)
                    && !label.toLowerCase(Locale.ROOT).contains(needle)) continue;
            options.add(JSONObject.of(
                    "primaryKey", className,
                    "value", className,
                    "label", label,
                    "description", className));
        }
        return options;
    }

    List<RuleChange> changes(String domainId, String postId, Object submitted, List<ObjectNode> errors, GovernancePanelCopy copy) {
        if (!(submitted instanceof Map<?, ?> input)) {
            errors.add(fieldError(DATA_PATH, "invalid_value", copy.get("policy.error.objectRequired")));
            return List.of();
        }
        Map<String, ClassFields> classes = classes(domainId, copy);
        Map<String, List<SysDataPermission>> saved = savedRules(domainId, postId);
        List<RuleChange> changes = new ArrayList<>();
        List<String> emptyClassLabels = new ArrayList<>();
        for (var entry : input.entrySet()) {
            String className = (String) entry.getKey();
            String path = DATA_PATH + "/" + PanelFormFields.pointer(className);
            ClassFields type = classes.get(className);
            if (type == null) {
                errors.add(fieldError(path, "invalid_option", copy.get("policy.error.unknownClass")));
                continue;
            }
            if (!(entry.getValue() instanceof Map<?, ?> classInput)) {
                errors.add(fieldError(path, "invalid_value", copy.get("policy.error.objectRequired")));
                continue;
            }
            int errorsBefore = errors.size();
            for (Object key : classInput.keySet()) {
                if (!MATRIX.equals(key) && !ROW.equals(key)) {
                    errors.add(fieldError(path + "/" + PanelFormFields.pointer((String) key),
                            "invalid_option", copy.get("policy.error.invalidField")));
                }
            }
            List<SysDataPermission> classRules = saved.getOrDefault(className, List.of());
            JSONObject oldMatrix = savedMatrix(classRules);
            String oldRow = savedRow(classRules);
            boolean hadSavedGrant = oldMatrix.values().stream().anyMatch(value -> !Objects.equals(value, 0))
                    || !oldRow.isBlank();
            JSONObject effectiveMatrix = oldMatrix;
            String matrixPath = path + "/" + MATRIX;
            if (classInput.containsKey(MATRIX)) {
                effectiveMatrix = validateMatrix(classInput.get(MATRIX), oldMatrix, type, matrixPath, errors, copy);
            }
            String effectiveRow = oldRow;
            String rowPath = path + "/" + ROW;
            if (classInput.containsKey(ROW)) {
                Object value = classInput.get(ROW);
                if (value != null && !(value instanceof String)) {
                    errors.add(fieldError(rowPath, "invalid_value", copy.get("policy.error.rowTextRequired")));
                } else {
                    effectiveRow = Objects.toString(value, "").trim();
                }
            }
            if (errors.size() > errorsBefore) continue;
            if (!hadSavedGrant && effectiveMatrix.isEmpty() && effectiveRow.isBlank()) {
                emptyClassLabels.add(type.label());
                continue;
            }
            if (classInput.containsKey(MATRIX) && !effectiveMatrix.equals(oldMatrix)) {
                if (effectiveMatrix.isEmpty()) {
                    List<String> ids = classRules.stream().filter(rule -> rule.getDataType() == 2).map(SysDataPermission::getId).toList();
                    if (!ids.isEmpty()) changes.add(new RuleChange(matrixPath, null, ids));
                } else {
                    changes.add(new RuleChange(matrixPath, rule(postId, className, 2, effectiveMatrix.toJSONString()), List.of()));
                }
            }
            if (classInput.containsKey(ROW)) {
                if (effectiveRow.isEmpty()) {
                    List<String> ids = classRules.stream().filter(rule -> rule.getDataType() == 1).map(SysDataPermission::getId).toList();
                    if (!ids.isEmpty()) changes.add(new RuleChange(rowPath, null, ids));
                } else if (!effectiveRow.equals(oldRow)) {
                    changes.add(new RuleChange(rowPath, rule(postId, className, 1, effectiveRow), List.of()));
                }
            }
        }
        if (!emptyClassLabels.isEmpty()) {
            String joined = String.join(copy.get("policy.list.separator"), emptyClassLabels);
            errors.add(fieldError(DATA_PATH, "required",
                    copy.format("policy.error.unconfiguredDataClasses", Map.of("classes", joined))));
        }
        return changes;
    }

    void save(String domainId, String policyId, List<RuleChange> changes, GovernancePanelCopy copy) {
        for (RuleChange change : changes) {
            if (change.rule() == null) {
                for (String id : change.deleteIds()) postPermissionSvc.deleteDataPermissionById(id, domainId);
                continue;
            }
            // The persistence owner validates the expression with the same DSL used to read it.
            try {
                change.rule().setPostId(policyId);
                postPermissionSvc.saveOrUpdateDataPermission(change.rule(), domainId);
            } catch (ServiceException | IllegalArgumentException error) {
                throw invalidForm(List.of(fieldError(change.path(), "invalid_value",
                        copy.format("policy.error.dataPermissionInvalid", Map.of("reason", error.getMessage())))), copy);
            }
        }
    }

    private Map<String, List<SysDataPermission>> savedRules(String domainId, String postId) {
        if (postId == null) return Map.of();
        Map<String, List<SysDataPermission>> saved = new LinkedHashMap<>();
        for (SysDataPermission rule : postPermissionSvc.getAllDataPermissionByPostId(postId, domainId)) {
            saved.computeIfAbsent(rule.getClassName(), key -> new ArrayList<>()).add(rule);
        }
        return saved;
    }

    private static JSONObject savedMatrix(List<SysDataPermission> rules) {
        return rules.stream().filter(rule -> rule.getDataType() == 2).reduce((left, right) -> right)
                .map(rule -> JSON.parseObject(rule.getPermission())).orElseGet(JSONObject::new);
    }

    private static int visibleFieldCount(JSONObject matrix) {
        int count = 0;
        for (Object value : matrix.values()) {
            if (Objects.equals(value, 1) || Objects.equals(value, 2)) count++;
        }
        return count;
    }

    private static String savedRow(List<SysDataPermission> rules) {
        return rules.stream().filter(rule -> rule.getDataType() == 1).reduce((left, right) -> right)
                .map(SysDataPermission::getPermission).orElse("");
    }

    private static JSONObject validateMatrix(Object submitted, JSONObject saved, ClassFields type,
            String path, List<ObjectNode> errors, GovernancePanelCopy copy) {
        JSONObject result = new JSONObject();
        if (!(submitted instanceof Map<?, ?> matrix)) {
            errors.add(fieldError(path, "invalid_value", copy.get("policy.error.objectRequired")));
            return result;
        }
        Map<String, MatrixRow> byKey = new LinkedHashMap<>();
        for (MatrixRow row : type.rows()) {
            byKey.put(row.key(), row);
        }
        for (var entry : matrix.entrySet()) {
            String key = (String) entry.getKey();
            Object value = entry.getValue();
            MatrixRow row = byKey.get(key);
            if (row == null) {
                if (saved.containsKey(key) && Objects.equals(saved.get(key), value)) result.put(key, value);
                else errors.add(fieldError(path, "invalid_option", copy.format("policy.error.unknownChoice", Map.of("value", key))));
            } else if (row.readOnly()) {
                // Primary key visibility follows whether the class has any granted field; caller values are ignored.
            } else if (!Objects.equals(value, 0)) {
                if (Objects.equals(value, 1) || Objects.equals(value, 2)
                        || (saved.containsKey(key) && Objects.equals(saved.get(key), value))) {
                    result.put(key, value);
                } else {
                    errors.add(fieldError(path, "invalid_option",
                            copy.format("policy.error.invalidTier", Map.of("field", key))));
                }
            }
        }
        if (!result.isEmpty() && type.primaryKey() != null && !type.primaryKey().isBlank()) {
            result.put(type.primaryKey(), 1);
        }
        return result;
    }

    private static void syncPrimaryKeyDisplay(JSONObject matrix, String primaryKey) {
        if (primaryKey == null || primaryKey.isBlank() || !matrix.containsKey(primaryKey)) return;
        boolean hasNonPrimaryKeyGrant = matrix.entrySet().stream()
                .anyMatch(entry -> !primaryKey.equals(entry.getKey()) && !Objects.equals(entry.getValue(), 0));
        matrix.put(primaryKey, hasNonPrimaryKeyGrant ? 1 : 0);
    }

    private Map<String, ClassFields> classes(String domainId, GovernancePanelCopy copy) {
        JSONObject schema = new JSONObject(adminService.getJSONRule(domainId));
        Map<String, ClassFields> classes = new LinkedHashMap<>();
        JSONArray definitions = schema.getJSONArray("classDef");
        for (int i = 0; i < definitions.size(); i++) {
            JSONObject type = definitions.getJSONObject(i);
            String name = type.getString("className");
            String primaryKey = DslUtil.getPrimaryKey(type);
            Map<String, MatrixRow> rows = new LinkedHashMap<>();
            JSONArray variables = new JSONArray();
            JSONArray attrs = type.getJSONArray("attrs");
            for (int j = 0; j < attrs.size(); j++) {
                JSONObject attr = attrs.getJSONObject(j);
                String key = attr.getString("name");
                String label = label(attr, "showName", key);
                String badge = nonBlank(attr.getString("type"));
                rows.put(key, new MatrixRow(key, label, badge, key.equals(primaryKey)));
                variables.add(variable(label, key, badge));
                JSONArray indicators = attr.getJSONArray("indicators");
                if (indicators == null) continue;
                for (int k = 0; k < indicators.size(); k++) {
                    JSONObject indicator = indicators.getJSONObject(k);
                    String indicatorName = indicator.getString("name");
                    String indicatorKey = key + "." + indicatorName;
                    rows.putIfAbsent(indicatorKey, new MatrixRow(indicatorKey, label(indicator, "desc", indicatorName),
                            copy.get("policy.field.indicator"), false));
                }
            }
            classes.put(name, new ClassFields(OntologyModelService.objectTypeLabel(name, type.getString("showName")),
                    primaryKey, List.copyOf(rows.values()), variables));
        }
        return classes;
    }

    private static JSONArray matrixRows(List<MatrixRow> rows, GovernancePanelCopy copy) {
        JSONArray result = new JSONArray();
        for (MatrixRow row : rows) {
            JSONObject description = JSONObject.of("key", row.key(), "label", row.label(), "description", row.key(),
                    "disabled", row.readOnly(), "disabledReason", row.readOnly() ? copy.get("policy.readonly.primaryKey") : null);
            if (row.badge() != null) description.put("badge", row.badge());
            result.add(description);
        }
        return result;
    }

    private static JSONArray parameters(List<Parameter> parameters, String labelPrefix, GovernancePanelCopy copy) {
        JSONArray result = new JSONArray();
        for (Parameter parameter : parameters) {
            // The reference is inserted inside a JSON string, as in the original condition editor.
            result.add(variable(labelPrefix == null ? parameter.name() : copy.get(labelPrefix + parameter.name()),
                    parameter.reference(), copy.get("policy.variable.type." + parameter.type())));
        }
        return result;
    }

    /** A derived attribute is labelled with the class field it is read from. */
    private static JSONArray derivedParameters(List<Parameter> parameters, GovernancePanelCopy copy) {
        JSONArray result = new JSONArray();
        for (Parameter parameter : parameters) {
            var source = parameter.source();
            result.add(variable(copy.format("policy.variable.derivedItem", Map.of("name", parameter.name(),
                            "className", source.className(), "valueField", source.valueField())),
                    parameter.reference(), copy.get("policy.variable.type." + parameter.type())));
        }
        return result;
    }

    private static JSONObject variable(String label, String value, String badge) {
        String json = JSON.toJSONString(value);
        JSONObject variable = JSONObject.of("label", label, "value", json.substring(1, json.length() - 1));
        if (badge != null) variable.put("badge", badge);
        return variable;
    }

    private static String label(JSONObject metadata, String key, String fallback) {
        String label = nonBlank(metadata.getString(key));
        return label == null ? fallback : label;
    }

    private static SysDataPermission rule(String postId, String className, int type, String permission) {
        SysDataPermission rule = new SysDataPermission();
        rule.setPostId(postId);
        rule.setClassName(className);
        rule.setDataType(type);
        rule.setPermission(permission);
        return rule;
    }
}
