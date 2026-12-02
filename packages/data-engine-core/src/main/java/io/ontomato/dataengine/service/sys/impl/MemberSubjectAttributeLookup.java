package io.ontomato.dataengine.service.sys.impl;

import java.util.LinkedHashMap;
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
 * The enterprise subject: the account profile of the signed-in member, plus the custom permission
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

    public MemberSubjectAttributeLookup(SysUserDao userDao, UserSvc userSvc, OrganizationSvc organizations) {
        this.organizations = organizations;
        this.userDao = userDao;
        this.userSvc = userSvc;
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
        if (PRINCIPAL.equals(source)) return customValue(user, attribute);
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

    /** A trimmed distinct list of the member's custom attribute values, or null when there are none. */
    private List<String> customValue(User user, String attribute) {
        Map<String, Map<String, List<String>>> attributes =
                userSvc.getPermissionAttributes(List.of(user.getId()), user.getDomainId());
        if (attributes == null) return null;
        List<String> values = attributes.getOrDefault(user.getId(), Map.of())
                .getOrDefault(attribute, List.of()).stream()
                .filter(Objects::nonNull).map(String::trim).filter(value -> !value.isEmpty())
                .distinct().collect(Collectors.toList());
        return values.isEmpty() ? null : values;
    }
}
