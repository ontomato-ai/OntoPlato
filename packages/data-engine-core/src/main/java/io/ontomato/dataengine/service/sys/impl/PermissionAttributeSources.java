package io.ontomato.dataengine.service.sys.impl;

import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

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
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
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
    static final List<String> UNIQUE_ACCOUNT_FIELDS = List.of("id", "loginCode");
    /** Compare the match field with the account field as stored. */
    public static final String EXACT = "exact";
    /**
     * Compare both sides lowercased: an identity source may normalize login names (the enterprise WeChat plugin
     * lowercases them) while the business class keeps the original spelling. Stored values are never changed.
     */
    public static final String IGNORE_CASE = "ignoreCase";
    static final List<String> MATCH_MODES = List.of(EXACT, IGNORE_CASE);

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

    /** Creates the definition of a derived attribute, or replaces the one with the same name. */
    public void save(PermissionAttributeSource source, String domainId, String actorId) {
        SystemUtils.assertParamNotEmpty(domainId, "domainId");
        requireUnrestrictedReader(actorId, domainId);
        SystemUtils.assertTrue(source != null, "A derived user attribute definition is required");
        SysPermissionAttrSource row = validated(source, domainId);
        try {
            transactions.executeWithoutResult(status -> {
                requireNoStoredValues(row.getAttrName(), domainId);
                SysPermissionAttrSource existing = row(row.getAttrName(), domainId);
                if (existing == null) sourceDao.insert(row);
                else sourceDao.update(existing.getId(), row);
            });
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    public void delete(String attrName, String domainId, String actorId) {
        requireUnrestrictedReader(actorId, domainId);
        String name = UserSvcImpl.attributeName(attrName);
        SysPermissionAttrSource existing = row(name, domainId);
        SystemUtils.assertTrue(existing != null, "No derived user attribute named " + name);
        try {
            sourceDao.deleteById(existing.getId());
        } finally {
            SaTokenSession.invalidateAuthorizationCache();
        }
    }

    /** Restores one stored definition of a domain configuration package, checked as a new definition would be. */
    public String restore(SysPermissionAttrSource row, String domainId) {
        SystemUtils.assertParamNotEmpty(row.getId(), "id");
        SystemUtils.assertTrue(domainId.equals(row.getDomainId()), "Invalid domain_id for derived attribute " + row.getId());
        SysPermissionAttrSource checked = validated(bean(row), domainId);
        SystemUtils.assertTrue(checked.getAttrName().equals(row.getAttrName()),
                "attr_name must be trimmed for derived attribute " + row.getId());
        SystemUtils.assertTrue(row(checked.getAttrName(), domainId) == null,
                "Duplicate derived attribute name: " + checked.getAttrName());
        requireNoStoredValues(checked.getAttrName(), domainId);
        SystemUtils.assertTrue(sourceDao.getById(row.getId()) == null, "Derived attribute id already exists: " + row.getId());
        row.setMatchMode(checked.getMatchMode());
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

    private SysPermissionAttrSource validated(PermissionAttributeSource source, String domainId) {
        String name = UserSvcImpl.attributeName(source.attrName());
        String className = required(source.className(), "className");
        String matchField = required(source.matchField(), "matchField");
        String valueField = required(source.valueField(), "valueField");
        String accountField = required(source.accountField(), "accountField");
        SystemUtils.assertTrue(UNIQUE_ACCOUNT_FIELDS.contains(accountField),
                "accountField must identify one account: one of " + UNIQUE_ACCOUNT_FIELDS);
        String match = source.match() == null || source.match().isBlank() ? EXACT : source.match().trim();
        SystemUtils.assertTrue(MATCH_MODES.contains(match), "match must be one of " + MATCH_MODES);
        Map<String, Map<String, Object>> fields =
                ParameterizedRowPermissionSvc.classFields(adminService.getJSONRule(domainId), className);
        requireStringField(fields, className, matchField);
        requireStringField(fields, className, valueField);
        return SysPermissionAttrSource.builder().domainId(domainId).attrName(name).className(className)
                .matchField(matchField).accountField(accountField).valueField(valueField).matchMode(match).build();
    }

    private void requireUnrestrictedReader(String actorId, String domainId) {
        UserPermissionSvc subject = permissions.getObject();
        SystemUtils.assertTrue(subject.resolveRoles(actorId, domainId).administrator()
                        || subject.getDataPermission(actorId, domainId).isFullData(),
                "Only domain administrators or members with full data access can define derived user attributes");
    }

    private static void requireStringField(Map<String, Map<String, Object>> fields, String className, String field) {
        Map<String, Object> definition = fields.get(field);
        SystemUtils.assertTrue(definition != null, "Field " + field + " does not exist in data class " + className);
        String type = String.valueOf(definition.get("type"));
        SystemUtils.assertTrue(STRING_TYPES.contains(type),
                "Field " + className + "." + field + " must be a string (varchar/text) field, it is " + type);
    }

    private void requireNoStoredValues(String attrName, String domainId) {
        long members = storedDao.queryList(CSysUserPermissionAttr.builder().domainIdEqual(domainId)
                .attrNames(Set.of(attrName)).build()).stream().map(row -> row.getUserId()).distinct().count();
        SystemUtils.assertTrue(members == 0, members + " members still store values under user attribute "
                + attrName + "; clear them before deriving it from an ontology class");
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

    private static String required(String value, String name) {
        String trimmed = trimmed(value);
        SystemUtils.assertTrue(trimmed != null, name + " must not be empty");
        return trimmed;
    }

    private static String trimmed(String value) {
        if (value == null) return null;
        String trimmed = value.trim();
        return trimmed.isEmpty() ? null : trimmed;
    }
}
