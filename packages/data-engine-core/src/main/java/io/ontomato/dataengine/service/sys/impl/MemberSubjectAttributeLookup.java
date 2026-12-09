package io.ontomato.dataengine.service.sys.impl;

import java.util.Collection;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import io.ontomato.dataengine.service.OrganizationScope;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import java.util.Map;
import java.util.Objects;
import java.util.function.Function;
import java.util.stream.Collectors;

import org.springframework.stereotype.Component;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.sys.UserSvc;

/**
 * The subject attributes: the account profile of the signed-in member, plus the custom permission
 * attributes they carry in the current domain.
 *
 * <p>These values back an action's preconditions, so they are read from the authenticated request and
 * the stored membership, never from the caller's parameters: a rule saying "only my own report" must
 * not be satisfiable by passing someone else's id. A missing account field or a cleared custom
 * attribute yields null, which no object value equals — a precondition that cannot be resolved refuses
 * the run instead of silently passing.</p>
 */
@Component
public class MemberSubjectAttributeLookup {
    /** Account profile of the user, addressed as {@code account.<attribute>}. */
    public static final String ACCOUNT = "account";
    /** Custom permission attributes of the member, addressed as {@code principal.<attribute>}. */
    public static final String PRINCIPAL = "principal";
    /** A list of organization codes in the subject's domain. */
    public static final String ORG = "org";


    /** The account profile fields a rule may reference, in display order. Credentials are not offered. */
    static final Map<String, Function<SysUser, String>> ACCOUNT_FIELDS = accountFields();

    private static Map<String, Function<SysUser, String>> accountFields() {
        Map<String, Function<SysUser, String>> fields = new LinkedHashMap<>();
        fields.put("id", SysUser::getId);
        fields.put("loginCode", SysUser::getLoginCode);
        fields.put("userName", SysUser::getUserName);
        fields.put("mobileNumber", SysUser::getMobileNumber);
        fields.put("email", SysUser::getEmail);
        fields.put("imsAdress", SysUser::getImsAdress);
        fields.put("notes", SysUser::getNotes);
        return fields;
    }

    /** The account field names this edition offers, in display order. */
    public static List<String> accountFieldNames() {
        return List.copyOf(ACCOUNT_FIELDS.keySet());
    }

    private final SysUserDao userDao;
    private final UserSvc userSvc;
    private final OrganizationSvc organizations;
    private final PermissionAttributeSources sources;

    public MemberSubjectAttributeLookup(SysUserDao userDao, UserSvc userSvc, OrganizationSvc organizations,
            PermissionAttributeSources sources) {
        this.organizations = organizations;
        this.userDao = userDao;
        this.userSvc = userSvc;
        this.sources = sources;
    }

    public List<String> supportedAccountFields() {
        return accountFieldNames();
    }

    public List<String> organizationCodes(User user, OrganizationScope scope) {
        return organizations.memberCodes(List.of(user.getId()), Set.of(scope), user.getDomainId()).get(user.getId()).get(scope);
    }

    public Object attribute(User user, String source, String attribute) {
        if (user == null || attribute == null) return null;

        SysUser account = account(user.getId());
        if (account == null) return null;
        if (ACCOUNT.equals(source)) return accountValue(account, attribute);
        if (PRINCIPAL.equals(source)) return customValue(account, user.getDomainId(), attribute);
        return null;
    }

    private SysUser account(String userId) {
        if (userId == null) return null;
        return userDao.getById(userId);
    }

    private String accountValue(SysUser account, String attribute) {
        Function<SysUser, String> field = ACCOUNT_FIELDS.get(attribute);
        if (field == null) return null;
        String value = field.apply(account);
        return value == null || value.isBlank() ? null : value.trim();
    }

    /** The member's custom attribute values, or null when there are none. */
    private List<String> customValue(SysUser account, String domainId, String attribute) {
        return principalValues(List.of(account), domainId, Set.of(attribute))
                .getOrDefault(account.getId(), Map.of()).get(attribute);
    }

    /**
     * The custom attribute values of members, for the requested names only: user id -> name -> trimmed distinct
     * non-empty values; a member without values for a name has no entry for it. Stored attributes and attributes
     * derived from an ontology class are both read here, so every reader of {@code principal.<name>} — row
     * conditions, action preconditions and declared parameter values — sees the same values.
     */
    public Map<String, Map<String, List<String>>> principalValues(
            Collection<SysUser> users, String domainId, Collection<String> names) {
        Map<String, Map<String, List<String>>> result = new LinkedHashMap<>();
        if (users.isEmpty() || names.isEmpty()) return result;
        Set<String> wanted = new LinkedHashSet<>(names);
        userSvc.getPermissionAttributes(users.stream().map(SysUser::getId).toList(), domainId)
                .forEach((userId, attributes) -> attributes.forEach((name, values) -> {
                    if (!wanted.contains(name)) return;
                    List<String> clean = values.stream().filter(Objects::nonNull).map(String::trim)
                            .filter(value -> !value.isEmpty()).distinct().toList();
                    if (!clean.isEmpty()) result.computeIfAbsent(userId, ignored -> new LinkedHashMap<>()).put(name, clean);
                }));
        // A name is either stored or derived in a domain, never both.
        sources.values(users, domainId, wanted).forEach((userId, attributes) ->
                result.computeIfAbsent(userId, ignored -> new LinkedHashMap<>()).putAll(attributes));
        return result;
    }
}
