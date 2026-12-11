package io.ontomato.dataengine.service.sys.impl;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.stream.Collectors;

import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.CSysPermissionAttrSource;
import io.ontomato.dataengine.dao.sys.CSysUserPermissionAttr;
import io.ontomato.dataengine.dao.sys.SysPermissionAttrSource;
import io.ontomato.dataengine.dao.sys.SysPermissionAttrSourceDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserPermissionAttrDao;
import io.ontomato.dataengine.dataAdapter.DslRowLimit;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.DslService;
import io.ontomato.dataengine.service.FormFields;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelRefusal;
import io.ontomato.dataengine.util.SaTokenSession;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.RequiredArgsConstructor;

/**
 * User attributes derived from an ontology class: a member's value is read from the domain's business data each
 * time it is needed, so the mapping (for example employee number by enterprise WeChat account) stays owned by that
 * class and is never copied onto members.
 *
 * <p>An attribute name has exactly one source in a domain: either members store values under it (typed in,
 * imported or synchronized by an identity plugin) or it is derived here. Every writer of stored values asks
 * {@link #requireNotDerived} first, and a definition is refused while members still store values under its name.
 *
 * <p>Only a domain administrator or a member with full data access defines or removes a derived attribute: a
 * definition reads any field of any class with full data access, so whoever defines it could otherwise read data
 * beyond their own permissions through member values.
 *
 * <p>The source class is read with full data access, not through the reader's own row and column permissions:
 * the reader may not see their own record, and a rule on the source class that references the attribute would
 * otherwise need itself to be resolved first. The values only bind permission conditions and are never returned
 * to the reader. A read that fails or comes back truncated is an error, never an empty value, so a broken source
 * cannot quietly become "this member has no value".
 */
@Service
@RequiredArgsConstructor
public class PermissionAttributeSources {

    private static final Set<String> STRING_TYPES = Set.of("varchar", "text");
    /** Account fields that identify one account: a shared value such as a display name would hand one person's values to another. */
    public static final List<String> UNIQUE_ACCOUNT_FIELDS = List.of("id", "loginCode");
    /** Compare the match field with the account field as stored. */
    public static final String EXACT = "exact";
    /**
     * Compare both sides lowercased: an identity source may normalize login names (the enterprise WeChat plugin
     * lowercases them) while the business class keeps the original spelling. Stored values are never changed.
     */
    public static final String IGNORE_CASE = "ignoreCase";
    public static final List<String> MATCH_MODES = List.of(EXACT, IGNORE_CASE);

    private final SysPermissionAttrSourceDao sourceDao;
    private final SysUserPermissionAttrDao storedDao;
    private final AdminService adminService;
    private final DslService dsl;
    private final TransactionTemplate transactions;
    /** Lazy: the permission service resolves row rules, which read derived attributes through this service. */
    private final ObjectProvider<UserPermissionSvc> permissions;

    public List<PermissionAttributeSource> list(String domainId) {
        return rows(domainId).stream().map(PermissionAttributeSources::bean).toList();
    }

    /** The derived attribute names of a domain. */
    public Set<String> names(String domainId) {
        return rows(domainId).stream().map(SysPermissionAttrSource::getAttrName)
                .collect(Collectors.toCollection(LinkedHashSet::new));
    }

    /** Refuses to store member values under a name that is derived in the domain. */
    public void requireNotDerived(Collection<String> attrNames, String domainId) {
        if (attrNames.isEmpty()) return;
        List<String> derived = sourceDao.queryList(CSysPermissionAttrSource.builder().domainIdEqual(domainId)
                .attrNames(new LinkedHashSet<>(attrNames)).build()).stream()
                .map(SysPermissionAttrSource::getAttrName).toList();
        SystemUtils.assertTrue(derived.isEmpty(), "User attributes " + derived
                + " are derived from an ontology class and cannot be stored on members");
    }

    /**
     * Saves a definition. {@code creating} refuses a name already defined in the domain; otherwise the definition
     * with the same name is replaced, or created when there is none. A refused definition carries its reasons by
     * form field, in {@code copy}'s language.
     */
    public void save(PermissionAttributeSource source, boolean creating, String domainId, String actorId,
            GovernancePanelCopy copy) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        requireDefiner(actorId, domainId, copy);
        try {
            transactions.executeWithoutResult(status -> {
                requireValid(source, creating, domainId, copy);
                SysPermissionAttrSource row = row(source, domainId);
                SysPermissionAttrSource existing = row(row.getAttrName(), domainId);
                if (existing == null) sourceDao.insert(row);
                else sourceDao.update(existing.getId(), row);
            });
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    public void delete(String attrName, String domainId, String actorId, GovernancePanelCopy copy) {
        requireDefiner(actorId, domainId, copy);
        SysPermissionAttrSource existing = require(attrName, domainId, copy);
        try {
            sourceDao.deleteById(existing.getId());
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    /** One definition of the domain; refused when the name is not defined there. */
    public PermissionAttributeSource get(String attrName, String domainId, GovernancePanelCopy copy) {
        return bean(require(attrName, domainId, copy));
    }

    /**
     * Why the actor may not define or remove derived attributes, or null when they may: a definition reads any field
     * of any class with full data access, so only a domain administrator or a member with full data access defines one.
     */
    public String definerRefusal(String actorId, String domainId, GovernancePanelCopy copy) {
        UserPermissionSvc subject = permissions.getObject();
        return subject.resolveRoles(actorId, domainId).administrator()
                || subject.getDataPermission(actorId, domainId).isFullData() ? null : copy.get("attribute.error.definer");
    }

    /**
     * The domain's classes in model order with their fields: what a definition may name. Saving checks a definition
     * against this same reading of the model, so a form offers exactly what a save accepts.
     */
    public Map<String, SourceClass> sourceClasses(String domainId) {
        Map<String, SourceClass> classes = new LinkedHashMap<>();
        for (Map<String, Object> classDef : ParameterizedRowPermissionSvc.classDefinitions(adminService.getJSONRule(domainId))) {
            String className = (String) classDef.get("className");
            Map<String, SourceField> fields = new LinkedHashMap<>();
            if (classDef.get("attrs") instanceof List<?> attrs) {
                for (Object attr : attrs) {
                    if (!(attr instanceof Map<?, ?> field) || !(field.get("name") instanceof String name)) continue;
                    fields.put(name, new SourceField(name, label(field.get("showName"), name), String.valueOf(field.get("type"))));
                }
            }
            classes.put(className, new SourceClass(className, label(classDef.get("showName"), className), fields));
        }
        return classes;
    }

    /** A class a definition may read from. */
    public record SourceClass(String className, String label, Map<String, SourceField> fields) {
        /** The fields a definition may match on or read: string fields. */
        public List<SourceField> textFields() {
            return fields.values().stream().filter(SourceField::text).toList();
        }
    }

    public record SourceField(String name, String label, String type) {
        public boolean text() {
            return STRING_TYPES.contains(type);
        }
    }

    /**
     * Why a definition cannot be saved, by form field ({@code /attrName}, {@code /className}, {@code /matchField},
     * {@code /accountField}, {@code /match}, {@code /valueField}), in {@code copy}'s language; empty when it can.
     */
    public List<ObjectNode> problems(PermissionAttributeSource source, boolean creating, String domainId,
            GovernancePanelCopy copy) {
        List<ObjectNode> problems = new ArrayList<>();
        String name = trimmed(source.attrName());
        if (name == null) {
            problems.add(FormFields.error("/attrName", "required", copy.get("attribute.error.nameRequired")));
        } else if (name.length() > 100) {
            problems.add(FormFields.error("/attrName", "value_too_long",
                    PanelFormFields.valueTooLongMessage(copy.tag(), 100)));
        } else if (ParameterizedRowPermissionSvc.reservedCustomName(name)) {
            problems.add(FormFields.error("/attrName", "invalid_format", copy.format("attribute.error.nameReserved", Map.of("name", name))));
        } else if (creating && row(name, domainId) != null) {
            problems.add(FormFields.error("/attrName", "already_exists", copy.format("attribute.error.nameDuplicate", Map.of("name", name))));
        } else {
            long members = storedValueMembers(name, domainId);
            if (members > 0) problems.add(FormFields.error("/attrName", "already_exists",
                    copy.format("attribute.error.storedValues", Map.of("count", members, "name", name))));
        }
        String className = trimmed(source.className());
        SourceClass type = className == null ? null : sourceClasses(domainId).get(className);
        if (className == null) {
            problems.add(FormFields.error("/className", "required", copy.get("attribute.error.classRequired")));
        } else if (type == null) {
            problems.add(FormFields.error("/className", "invalid_option",
                    copy.format("attribute.error.classNotFound", Map.of("className", className))));
        }
        textFieldProblem("/matchField", source.matchField(), type, copy).ifPresent(problems::add);
        textFieldProblem("/valueField", source.valueField(), type, copy).ifPresent(problems::add);
        String accountField = trimmed(source.accountField());
        if (accountField == null || !UNIQUE_ACCOUNT_FIELDS.contains(accountField)) {
            problems.add(FormFields.error("/accountField", "invalid_option", copy.get("attribute.error.accountField")));
        }
        if (!MATCH_MODES.contains(match(source))) {
            problems.add(FormFields.error("/match", "invalid_option", copy.get("attribute.error.match")));
        }
        return problems;
    }

    /** Restores one stored definition of a domain configuration package, checked as a new definition would be. */
    public String restore(SysPermissionAttrSource row, String domainId) {
        SystemUtils.assertParamNotEmpty(row.getId(), "id");
        SystemUtils.assertTrue(domainId.equals(row.getDomainId()), "Invalid domain_id for derived attribute " + row.getId());
        PermissionAttributeSource source = bean(row);
        requireValid(source, true, domainId, GovernancePanelCopy.of("en"));
        SystemUtils.assertTrue(row.getAttrName().equals(trimmed(row.getAttrName())),
                "attr_name must be trimmed for derived attribute " + row.getId());
        SystemUtils.assertTrue(sourceDao.getById(row.getId()) == null, "Derived attribute id already exists: " + row.getId());
        row.setMatchMode(match(source));
        return sourceDao.insertStoredRow(row);
    }

    /**
     * The values of the requested derived attributes for each user: user id -> attribute name -> distinct trimmed
     * non-empty values. Names that are not derived in the domain are ignored; a user without a matching record has
     * no entry for that name. Under {@code ignoreCase}, records whose match values differ only in case all count.
     */
    public Map<String, Map<String, List<String>>> values(
            Collection<SysUser> users, String domainId, Collection<String> attrNames, DerivedAttributeReads reads) {
        Map<String, Map<String, List<String>>> result = new LinkedHashMap<>();
        if (users.isEmpty() || attrNames.isEmpty()) return result;
        List<SysPermissionAttrSource> sources = sourceDao.queryList(CSysPermissionAttrSource.builder()
                .domainIdEqual(domainId).attrNames(new LinkedHashSet<>(attrNames)).build());
        for (SysPermissionAttrSource source : sources) {
            Map<String, String> keyByUser = new LinkedHashMap<>();
            for (SysUser user : users) {
                String key = MemberSubjectAttributeLookup.ACCOUNT_FIELDS.get(source.getAccountField()).apply(user);
                if (key != null) keyByUser.put(user.getId(), comparable(source, key));
            }
            if (keyByUser.isEmpty()) continue;
            Set<String> keys = new LinkedHashSet<>(keyByUser.values());
            // ignoreCase reads the whole class whatever the keys, so one read serves every batch of members.
            Map<String, List<String>> byKey = reads.read(
                    IGNORE_CASE.equals(source.getMatchMode()) ? List.of(source.getId()) : List.of(source.getId(), keys),
                    () -> read(source, keys, domainId));
            keyByUser.forEach((userId, key) -> {
                List<String> values = byKey.get(key);
                if (values != null) result.computeIfAbsent(userId, ignored -> new LinkedHashMap<>())
                        .put(source.getAttrName(), values);
            });
        }
        return result;
    }

    /** The form in which a match value and an account value are compared. */
    private static String comparable(SysPermissionAttrSource source, String value) {
        return IGNORE_CASE.equals(source.getMatchMode()) ? value.toLowerCase(Locale.ROOT) : value;
    }

    /**
     * Comparable match value -> distinct values of the value field: over the records matching one of the keys, or
     * under {@code ignoreCase} over every record. The query layer has no case-insensitive comparison, so
     * {@code ignoreCase} reads the whole source class and compares here; a source class larger than one read returns
     * is then an error, as any truncated read is.
     */
    private Map<String, List<String>> read(SysPermissionAttrSource source, Set<String> keys, String domainId) {
        UserDataPermission full = new UserDataPermission();
        full.setFullData(true);
        Map<String, Object> raw = dsl.executeV1ForDomain(query(source, keys), full, domainId);
        JSONObject result = JSON.parseObject(JSON.toJSONString(raw));
        if (result.get("error") != null) {
            throw new ServiceException("Derived user attribute " + source.getAttrName() + " could not be read from "
                    + source.getClassName() + ": " + result.get("error"));
        }
        JSONObject datum = result.getJSONArray("data").getJSONObject(0);
        if (Boolean.TRUE.equals(datum.getBoolean(DslRowLimit.TRUNCATED))) {
            throw new ServiceException(IGNORE_CASE.equals(source.getMatchMode())
                    ? "Derived user attribute " + source.getAttrName() + " matches " + source.getClassName() + "."
                            + source.getMatchField() + " ignoring case, which reads the whole class, and "
                            + source.getClassName() + " holds more records than one read returns ("
                            + datum.get(DslRowLimit.ROW_LIMIT) + "); match exactly instead, or store "
                            + source.getClassName() + "." + source.getMatchField() + " in lowercase and match exactly"
                    : "Derived user attribute " + source.getAttrName() + " matched more records of "
                            + source.getClassName() + " than one read returns (" + datum.get(DslRowLimit.ROW_LIMIT) + ")");
        }
        Map<String, LinkedHashSet<String>> grouped = new LinkedHashMap<>();
        for (Object item : datum.getJSONArray("answer")) {
            JSONObject record = JSONObject.from(item);
            String matched = record.getString("matched");
            String value = trimmed(record.getString("value"));
            if (matched == null || value == null) continue;
            grouped.computeIfAbsent(comparable(source, matched), ignored -> new LinkedHashSet<>()).add(value);
        }
        Map<String, List<String>> values = new LinkedHashMap<>();
        grouped.forEach((key, set) -> values.put(key, List.copyOf(set)));
        return values;
    }

    private static JSONObject query(SysPermissionAttrSource source, Set<String> keys) {
        JSONObject object = JSONObject.of("idx", 0, "variable", "o", "class", source.getClassName());
        if (!IGNORE_CASE.equals(source.getMatchMode())) object.put("conditions", JSONObject.of("properties", JSONObject.of(
                "field", source.getMatchField(), "operator", "in", "value", JSONArray.from(keys))));
        JSONObject output = JSONObject.of("to_user", true, "fields", JSONArray.of(
                JSONObject.of("variable", "o", "field", source.getMatchField(), "as", "matched"),
                JSONObject.of("variable", "o", "field", source.getValueField(), "as", "value")));
        JSONObject step = JSONObject.of(
                "graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object))),
                        "pattern_logic", "and"),
                "output", output);
        return JSONObject.of("problem", "", "answer", JSONObject.of("steps", JSONArray.of(step)));
    }

    private void requireValid(PermissionAttributeSource source, boolean creating, String domainId, GovernancePanelCopy copy) {
        List<ObjectNode> problems = problems(source, creating, domainId, copy);
        if (problems.isEmpty()) return;
        throw new GovernancePanelRefusal("PERMISSION_ATTRIBUTE_INVALID", problems.stream()
                .map(problem -> problem.path("message").asText()).collect(Collectors.joining("; ")), problems);
    }

    private void requireDefiner(String actorId, String domainId, GovernancePanelCopy copy) {
        String refusal = definerRefusal(actorId, domainId, copy);
        if (refusal != null) throw new GovernancePanelRefusal("PERMISSION_ATTRIBUTE_DEFINER_REQUIRED", refusal);
    }

    private SysPermissionAttrSource require(String attrName, String domainId, GovernancePanelCopy copy) {
        String name = trimmed(attrName);
        SysPermissionAttrSource existing = name == null ? null : row(name, domainId);
        if (existing == null) throw new GovernancePanelRefusal("PERMISSION_ATTRIBUTE_NOT_FOUND",
                copy.format("attribute.error.notFound", Map.of("name", String.valueOf(name))));
        return existing;
    }

    private Optional<ObjectNode> textFieldProblem(String pointer, String value, SourceClass type, GovernancePanelCopy copy) {
        String field = trimmed(value);
        if (field == null) return Optional.of(FormFields.error(pointer, "required", copy.get("attribute.error.fieldRequired")));
        if (type == null) return Optional.empty();
        SourceField definition = type.fields().get(field);
        if (definition == null) return Optional.of(FormFields.error(pointer, "invalid_option",
                copy.format("attribute.error.fieldNotFound", Map.of("field", field, "className", type.className()))));
        if (!definition.text()) return Optional.of(FormFields.error(pointer, "invalid_option", copy.format(
                "attribute.error.fieldNotText", Map.of("field", type.className() + "." + field, "type", definition.type()))));
        return Optional.empty();
    }

    /** The row of a definition that {@link #problems} accepted. */
    private static SysPermissionAttrSource row(PermissionAttributeSource source, String domainId) {
        return SysPermissionAttrSource.builder().domainId(domainId).attrName(trimmed(source.attrName()))
                .className(trimmed(source.className())).matchField(trimmed(source.matchField()))
                .accountField(trimmed(source.accountField())).valueField(trimmed(source.valueField()))
                .matchMode(match(source)).build();
    }

    /** The match mode, {@code exact} when omitted. */
    private static String match(PermissionAttributeSource source) {
        String match = trimmed(source.match());
        return match == null ? EXACT : match;
    }

    private long storedValueMembers(String attrName, String domainId) {
        return storedDao.queryList(CSysUserPermissionAttr.builder().domainIdEqual(domainId)
                .attrNames(Set.of(attrName)).build()).stream().map(row -> row.getUserId()).distinct().count();
    }

    private static String label(Object showName, String fallback) {
        String label = showName instanceof String text ? trimmed(text) : null;
        return label == null ? fallback : label;
    }

    private List<SysPermissionAttrSource> rows(String domainId) {
        return sourceDao.queryList(CSysPermissionAttrSource.builder().domainIdEqual(domainId).build());
    }

    private SysPermissionAttrSource row(String attrName, String domainId) {
        return sourceDao.queryList(CSysPermissionAttrSource.builder().domainIdEqual(domainId)
                .attrNameEqual(attrName).build()).stream().findFirst().orElse(null);
    }

    private static PermissionAttributeSource bean(SysPermissionAttrSource row) {
        return new PermissionAttributeSource(row.getAttrName(), row.getClassName(), row.getMatchField(),
                row.getAccountField(), row.getValueField(), row.getMatchMode());
    }

    private static String trimmed(String value) {
        if (value == null) return null;
        String trimmed = value.trim();
        return trimmed.isEmpty() ? null : trimmed;
    }
}
