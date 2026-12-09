package io.ontomato.dataengine.service.sys.impl;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.context.request.RequestContextHolder;

import io.ontomato.dataengine.dao.sys.*;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.DslService;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantDraft;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantRecipient;
import io.ontomato.dataengine.service.sys.OrganizationSvc.GrantScope;
import io.ontomato.dataengine.service.sys.OrganizationSvc.PositionDraft;
import io.ontomato.dataengine.service.sys.bean.EffectivePermissionView;
import io.ontomato.dataengine.service.sys.bean.permission.FieldPermission;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.test.EmptyLockTables;
import io.ontomato.dataengine.test.InMemoryDao;
import io.ontomato.dataengine.test.PseudoTransactionManager;

/**
 * Organization permission facts in memory, shared by service and HTTP boundary tests; every result is
 * recomputed from the current facts.
 */
/** Company > Sales > Sales East, and Ops beside Sales, all in domain A; domain B has its own Sales. */
public final class OrganizationWorld {
    public final InMemoryDao<SysUser> users = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysDomainMembership> domainMembers = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysRole> roles = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysRoleUserRlt> directRoles = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysRolePostRlt> rolePosts = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysPost> posts = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysDataPermission> data = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysUserPermissionAttr> attrs = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysOrgUnit> units = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysOrgMembership> memberships = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysOrgPosition> positions = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysOrgPositionAssignment> assignments = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysOrgRoleGrant> grants = new InMemoryDao<>(List.of());
    public final InMemoryDao<SysOrgGrantScope> scopes = new InMemoryDao<>(List.of());
    public final OrganizationSvcImpl organization;
    public final UserPermissionSvcImpl permissions;
    public final ParameterizedRowPermissionSvc rowRules;
    public final UserSvcImpl userSvc;
    public final AdminService admin = mock(AdminService.class);
    public final InMemoryDao<SysPermissionAttrSource> attrSources = new InMemoryDao<>(List.of());
    /** Records of the business class that derived attributes read, as field name -> value. */
    public final List<Map<String, String>> sourceRecords = new java.util.concurrent.CopyOnWriteArrayList<>();
    /** Answers derived attribute reads from {@link #sourceRecords}; tests may stub a failure instead. */
    public final DslService dsl = mock(DslService.class);
    public final PermissionAttributeSources attributeSources;
    /** Who may define derived attributes; the world's own permission service unless a test swaps it. */
    public io.ontomato.dataengine.service.sys.UserPermissionSvc definers;

    OrganizationWorld() throws Exception {
        RequestContextHolder.resetRequestAttributes();
        SysUserDao userDao = users.proxy(SysUserDao.class);
        when(dsl.executeV1ForDomain(any(), any(), anyString())).thenAnswer(call -> sourceAnswer(call.getArgument(0)));
        attributeSources = new PermissionAttributeSources(attrSources.proxy(SysPermissionAttrSourceDao.class),
                attrs.proxy(SysUserPermissionAttrDao.class), admin, dsl, new TransactionTemplate(new PseudoTransactionManager()),
                definerProvider());
        DomainMembershipSvc domainMembership = new DomainMembershipSvc(domainMembers.proxy(SysDomainMembershipDao.class),
                new InMemoryDao<>(List.of(new SysDomain("A", "A", ""), new SysDomain("B", "B", "")))
                        .proxy(SysDomainDao.class), userDao);
        organization = new OrganizationSvcImpl(units.proxy(SysOrgUnitDao.class), memberships.proxy(SysOrgMembershipDao.class),
                positions.proxy(SysOrgPositionDao.class), assignments.proxy(SysOrgPositionAssignmentDao.class),
                grants.proxy(SysOrgRoleGrantDao.class), attrs.proxy(SysUserPermissionAttrDao.class),
                scopes.proxy(SysOrgGrantScopeDao.class), userDao, roles.proxy(SysRoleDao.class),
                domainMembership, new TransactionTemplate(new PseudoTransactionManager()), EmptyLockTables.jdbcTemplate());
        when(admin.getJSONRule(anyString())).thenReturn(Map.of("classDef",
                List.of(Map.of("className", "Order", "attrs",
                        List.of(Map.of("name", "region", "type", "varchar"), Map.of("name", "owner", "type", "text"),
                                Map.of("name", "amount", "type", "int"))),
                        ParameterizedRowConditionExecutionTest.LEAD_CLASS)));
        userSvc = new UserSvcImpl(userDao, null, attrs.proxy(SysUserPermissionAttrDao.class), organization,
                domainMembership, domainMembers.proxy(SysDomainMembershipDao.class),
                new InMemoryDao<SysApiKey>(List.of()).proxy(SysApiKeyDao.class),
                new TransactionTemplate(new PseudoTransactionManager()), EmptyLockTables.jdbcTemplate(),
                org.mockito.Mockito.mock(io.ontomato.dataengine.service.PlatformEvents.class), GovernanceProviders.noop(), org.mockito.Mockito.mock(io.ontomato.dataengine.schedules.TaskStore.class), attributeSources);
        rowRules = new ParameterizedRowPermissionSvc(admin, userDao, domainMembership, organization,
                new MemberSubjectAttributeLookup(userDao, userSvc, organization, attributeSources));
        permissions = new UserPermissionSvcImpl(directRoles.proxy(SysRoleUserRltDao.class), rolePosts.proxy(SysRolePostRltDao.class),
                data.proxy(SysDataPermissionDao.class),
                userDao, roles.proxy(SysRoleDao.class),
                posts.proxy(SysPostDao.class), organization,
                rowRules, domainMembership);

        for (String id : List.of("boss", "deputy", "emp1", "emp2", "emp3", "opsEmp", "bUser")) {
            users.records().add(DomainIdentityContractTest.account(id));
            domainMembership.add(id, "bUser".equals(id) ? "B" : "A", false);
        }
        domainMembership.add("emp1", "B", false);
        unit("company", "0", "A"); unit("sales", "company", "A"); unit("east", "sales", "A"); unit("ops", "company", "A");
        unit("bSales", "0", "B");

        // Staff: each member sees orders of the member's own region, with the amount column only.
        role("staff", "A"); dataPolicy("staffPolicy", "A", "staff",
                "{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"in\","
                        + "\"value\":\"{{principal.region}}\"}]}",
                "{\"amount\":1}");
        role("vip", "A"); dataPolicy("vipPolicy", "A", "vip", literal("VIP"), "{\"secret\":1}");
        SysPost vipOperations = new SysPost(); vipOperations.setId("vipOperations"); vipOperations.setPostType(1);
        vipOperations.setDomainId("A"); posts.records().add(vipOperations);
        rolePosts.records().add(SysRolePostRlt.builder().id("vipOperations-rlt").roleId("vip")
                .postId("vipOperations").postType(1).build());
        role("opsRole", "A"); dataPolicy("opsPolicy", "A", "opsRole", literal("OPS"), "{\"amount\":1}");
        role("bStaff", "B"); dataPolicy("bPolicy", "B", "bStaff", literal("B-ONLY"), "{\"amount\":1}");

        grant("subtree", "sales", "staff", "A");
        grant("subtree", "ops", "opsRole", "A");
        grant("subtree", "bSales", "bStaff", "B");
        directRoles.records().add(SysRoleUserRlt.builder().id("d1").userId("emp1").roleId("vip").build());

        attr("boss", "hq"); attr("deputy", "hq2"); attr("emp1", "north"); attr("emp2", "south");
        attr("emp3", "east"); attr("opsEmp", "west"); attr("bUser", "b-region");
    }

    void unit(String id, String parentId, String domainId) {
        units.records().add(SysOrgUnit.builder().id(id).parentId(parentId).name(id).code("code-" + id).domainId(domainId).sort(0).build());
    }

    void role(String id, String domainId) {
        SysRole role = new SysRole(); role.setId(id); role.setRoleName(id); role.setDomainId(domainId); role.setRoleType(0);
        roles.records().add(role);
    }

    void dataPolicy(String id, String domainId, String roleId, String rowRule, String fields) {
        dataPolicy(id, domainId, roleId, "Order", rowRule, fields);
    }

    void dataPolicy(String id, String domainId, String roleId, String className, String rowRule, String fields) {
        SysPost post = new SysPost(); post.setId(id); post.setPostName(id); post.setPostType(2); post.setDomainId(domainId);
        posts.records().add(post);
        rolePosts.records().add(SysRolePostRlt.builder().id(id + "-rlt").roleId(roleId).postId(id).postType(2).build());
        data.records().add(dataPermission(id + "-row", id, 1, className, rowRule));
        data.records().add(dataPermission(id + "-col", id, 2, className, fields));
    }

    SysDataPermission dataPermission(String id, String postId, int type, String className, String permission) {
        SysDataPermission value = new SysDataPermission();
        value.setId(id); value.setPostId(postId); value.setDataType(type); value.setClassName(className); value.setPermission(permission);
        return value;
    }

    String literal(String region) {
        return "{\"operator\":\"logic\",\"and\":[{\"field\":\"region\",\"operator\":\"=\",\"value\":\""
                + region + "\"}]}";
    }

    void grant(String type, String sourceId, String roleId, String domainId) {
        grants.records().add(SysOrgRoleGrant.builder().id(type + sourceId + roleId).grantType(type)
                .sourceId(sourceId).roleId(roleId).domainId(domainId).build());
    }

    void attr(String userId, String region) {
        attrs.records().removeIf(attr -> attr.getUserId().equals(userId));
        attrs.records().add(SysUserPermissionAttr.builder().id("attr-" + userId).domainId("A")
                .userId(userId).attrName("region").attrValue(region).build());
    }

    void customAttr(String userId, String domainId, String name, String... values) {
        attrs.records().removeIf(attr -> attr.getUserId().equals(userId) && attr.getDomainId().equals(domainId)
                && attr.getAttrName().equals(name));
        for (String value : values) {
            attrs.records().add(SysUserPermissionAttr.builder().id("attr-" + userId + domainId + name + value)
                    .domainId(domainId).userId(userId).attrName(name).attrValue(value).build());
        }
    }

    @SuppressWarnings("unchecked")
    private org.springframework.beans.factory.ObjectProvider<io.ontomato.dataengine.service.sys.UserPermissionSvc> definerProvider() {
        org.springframework.beans.factory.ObjectProvider<io.ontomato.dataengine.service.sys.UserPermissionSvc> provider =
                mock(org.springframework.beans.factory.ObjectProvider.class);
        when(provider.getObject()).thenAnswer(call -> definers == null ? permissions : definers);
        return provider;
    }

    /** Derives a domain A attribute from {@link #sourceRecords}, as a saved definition would. */
    void derive(String attrName, String matchField, String accountField, String valueField) {
        derive(attrName, matchField, accountField, valueField, PermissionAttributeSources.EXACT);
    }

    void derive(String attrName, String matchField, String accountField, String valueField, String matchMode) {
        attrSources.records().removeIf(source -> source.getAttrName().equals(attrName));
        attrSources.records().add(SysPermissionAttrSource.builder().id("source-" + attrName).domainId("A")
                .attrName(attrName).className("Employee").matchField(matchField).accountField(accountField)
                .valueField(valueField).matchMode(matchMode).build());
    }

    /** The rows of one derived attribute read: records whose match field is in the requested keys, or all records. */
    private Map<String, Object> sourceAnswer(com.alibaba.fastjson2.JSONObject query) {
        var step = query.getJSONObject("answer").getJSONArray("steps").getJSONObject(0);
        var conditions = step.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0).getJSONArray("objects")
                .getJSONObject(0).getJSONObject("conditions");
        var condition = conditions == null ? null : conditions.getJSONObject("properties");
        var fields = step.getJSONObject("output").getJSONArray("fields");
        List<Map<String, Object>> rows = new java.util.ArrayList<>();
        for (Map<String, String> record : sourceRecords) {
            if (condition != null && !condition.getJSONArray("value").toJavaList(String.class)
                    .contains(record.get(condition.getString("field")))) continue;
            Map<String, Object> row = new java.util.LinkedHashMap<>();
            for (int i = 0; i < fields.size(); i++) {
                var output = fields.getJSONObject(i);
                row.put(output.getString("as"), record.get(output.getString("field")));
            }
            rows.add(row);
        }
        return Map.of("data", List.of(Map.of("answer", rows)));
    }

    void join(String userId, String orgId) {
        organization.saveMembership(userId, orgId, "A");
    }

    String position(String orgId, String name, Set<String> assignees) {
        return organization.savePosition(new PositionDraft(null, orgId, name, "", assignees), "A");
    }

    /** Saves the whole grant of the recipient through the service, editing it when it already exists. */
    void grantTo(GrantRecipient recipient, Set<String> roleIds, GrantScope... scopes) {
        boolean exists = grants.records().stream().anyMatch(g -> recipient.equals(new GrantRecipient(g.getGrantType(), g.getSourceId())))
                || this.scopes.records().stream().anyMatch(g -> recipient.equals(new GrantRecipient(g.getGrantType(), g.getSourceId())));
        organization.saveGrant(new GrantDraft(exists ? recipient : null, recipient, roleIds, Set.of(scopes)), "A");
    }

    static GrantRecipient holders(String positionId) {
        return new GrantRecipient(SysOrgRoleGrant.POSITION, positionId);
    }

    static GrantRecipient members(String orgId) {
        return new GrantRecipient(SysOrgRoleGrant.ORGANIZATION, orgId);
    }

    static GrantScope subtree(String orgId) {
        return new GrantScope(SysOrgRoleGrant.SUBTREE, orgId, null);
    }

    static GrantScope organizationOnly(String orgId) {
        return new GrantScope(SysOrgRoleGrant.ORGANIZATION, orgId, null);
    }

    static GrantScope positionScope(String positionId) {
        return new GrantScope(SysOrgRoleGrant.POSITION, positionId, null);
    }

    static GrantScope member(String orgId, String userId) {
        return new GrantScope(SysOrgGrantScope.MEMBER, orgId, userId);
    }

    EffectivePermissionView view(String userId) {
        return permissions.getEffectivePermissionView(userId, "A");
    }

    Set<String> rows(UserDataPermission permission) {
        return PermissionQueryFixture.rows(permission, "region",
                List.of("hq2", "hq", "north", "south", "east", "west", "VIP", "OPS", "B-ONLY", "b-region", "ungranted"));
    }

    Set<String> columns(UserDataPermission permission) {
        return permission.getFieldPermissions().stream().map(FieldPermission::getVisibleFields)
                .flatMap(Collection::stream).collect(Collectors.toSet());
    }

    /**
     * Sales head and deputy both see the organization data of Sales and its descendants, shared with each position
     * without any extra role; emp1, emp2 are staff.
     */
    public static OrganizationWorld staffed() throws Exception {
        OrganizationWorld w = new OrganizationWorld();
        w.join("boss", "sales"); w.join("deputy", "sales");
        w.join("emp1", "sales"); w.join("emp2", "east"); w.join("opsEmp", "ops");
        w.grantTo(holders(w.position("sales", "Head", Set.of("boss"))), Set.of(), subtree("sales"));
        w.grantTo(holders(w.position("sales", "Deputy head", Set.of("deputy"))), Set.of(), subtree("sales"));
        w.position("sales", "Clerk", Set.of("emp1"));
        return w;
    }

    public String positionId(String name) {
        return positions.records().stream().filter(p -> p.getName().equals(name)).findFirst().orElseThrow().getId();
    }
}
