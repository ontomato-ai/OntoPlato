package io.ontomato.dataengine.service.sys.panel;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.controller.sys.GovernancePanelController;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.utils.UserEncryptUtil;
import io.ontomato.dataengine.dao.sys.SysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrant;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.OrganizationSvc.UserOrganizationAuthorization;
import io.ontomato.dataengine.service.sys.RoleResolution;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.ApiKeyBatchResult;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.Arrays;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.ResourceBundle;
import java.util.Set;
import java.util.TreeSet;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.core.annotation.AnnotatedElementUtils;
import org.springframework.transaction.support.TransactionTemplate;
import org.springframework.web.bind.annotation.RequestMapping;

class GovernancePanelCopyAndHelperTest {

    private static final List<String> SUPPORTED_LOCALES = List.of(
            "en", "zh-CN", "zh-TW", "ja", "fr", "de", "it", "ar");

    @Test
    void loadsAllEightSupportedLocalesWithFullKeyParityAndUtf8Encoding() {
        ResourceBundle base = ResourceBundle.getBundle(
                "governance_panel",
                Locale.ROOT,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES));
        Set<String> expectedKeys = new TreeSet<>(base.keySet());
        assertFalse(expectedKeys.isEmpty(), "Base governance_panel.properties must not be empty");

        for (String tag : SUPPORTED_LOCALES) {
            GovernancePanelCopy copy = GovernancePanelCopy.of(tag);
            assertEquals(Locale.forLanguageTag(tag), copy.locale(), "Matched locale for " + tag);
            for (String key : expectedKeys) {
                String value = copy.get(key);
                assertNotNull(value, "Missing key " + key + " in locale " + tag);
                assertFalse(value.isBlank(), "Blank value for key " + key + " in locale " + tag);
            }
        }

        // Verify UTF-8 decoding for non-ASCII locales (no ISO-8859-1 mojibake).
        assertTrue(GovernancePanelCopy.of("zh-CN").get("user.field.loginCode").contains("登录"));
        assertTrue(GovernancePanelCopy.of("zh-TW").get("user.field.loginCode").contains("登入"));
        assertTrue(GovernancePanelCopy.of("ja").get("user.field.loginCode").contains("ログイン"));
        assertNotEquals(
                GovernancePanelCopy.of("en").get("user.field.loginCode"),
                GovernancePanelCopy.of("ar").get("user.field.loginCode"));

        // Verify fallback matching.
        assertEquals(Locale.ENGLISH, GovernancePanelCopy.of(null).locale());
        assertEquals(Locale.ENGLISH, GovernancePanelCopy.of("").locale());
        assertEquals(Locale.ENGLISH, GovernancePanelCopy.of("ko-KR").locale());
        assertEquals(Locale.forLanguageTag("zh-CN"), GovernancePanelCopy.of("zh").locale());
        assertEquals(Locale.forLanguageTag("zh-TW"), GovernancePanelCopy.of("zh_HK").locale());

        String formatted = GovernancePanelCopy.of("en").format("user.error.attrNameDuplicate", Map.of("name", "region"));
        assertTrue(formatted.contains("region"), "Formatted message should substitute {name}: " + formatted);
    }

    @Test
    void effectiveManagementGroupRowsResolveTheirFieldLabelsInEveryLocale() {
        var users = mock(SysUserDao.class);
        var memberships = mock(SysDomainMembershipDao.class);
        var policies = mock(AuthorizationPolicies.class);
        var service = new UserGovernancePanelSvc(
                mock(UserSvc.class), mock(RoleSvc.class), mock(UserPermissionSvc.class), policies,
                mock(RoleGovernancePanelSvc.class), users, mock(SysRoleDao.class),
                mock(SysDomainDao.class), memberships, mock(TransactionTemplate.class));
        var user = new SysUser();
        user.setId("u1");
        user.setActive(1);
        when(users.getById("u1")).thenReturn(user);
        when(memberships.queryList(any())).thenReturn(List.of(new SysDomainMembership()));
        var group = new ManagementOperations.Group(
                "authorization",
                List.of(ManagementOperations.Access.READ, ManagementOperations.Access.CHANGE),
                List.of(
                        new ManagementOperations.Operation(AuthorizationPolicies.READ, "Read policies", ManagementOperations.Access.READ),
                        new ManagementOperations.Operation(AuthorizationPolicies.CHANGE, "Change policies", ManagementOperations.Access.CHANGE)));
        when(policies.managementGroups()).thenReturn(List.of(group));
        when(policies.subjectPolicyGrants("d1", "u1")).thenReturn(new AuthorizationPolicies.SubjectPolicyGrants(
                List.of(new io.ontomato.dataengine.service.authorization.AuthorizationTypes.ManagementGroupGrant(
                        "authorization", ManagementOperations.Access.READ)),
                List.of()));

        for (String tag : SUPPORTED_LOCALES) {
            var copy = GovernancePanelCopy.of(tag);
            var rows = service.effectiveManagementGroups("d1", "u1", copy);
            assertEquals(1, rows.size(), tag);
            var row = rows.getFirst();
            assertEquals("authorization", row.getString("primaryKey"), tag);
            assertEquals(JSONObject.of(
                    "id", "authorization",
                    "name", copy.get("policy.opGroup.authorization"),
                    "access", copy.get("policy.access.read"),
                    "operationCount", 2),
                    row.getJSONObject("fields"), tag);
            assertEquals(Map.of(
                    "id", copy.get("user.effective.field.id"),
                    "name", copy.get("user.effective.field.name"),
                    "access", copy.get("user.effective.field.access"),
                    "operationCount", copy.get("user.effective.field.operationCount")),
                    row.get("fieldLabels"), tag);
        }
    }

    @Test
    void buildsValidFormDescriptionAndOptionPayloads() {
        JSONArray fields = new JSONArray();
        fields.add(GovernancePanelFormHelper.field(
                "/name",
                "Name",
                GovernancePanelFormHelper.textControl(false, 64),
                JSONObject.of("type", "string"),
                true,
                false,
                null,
                "Help text",
                "Warning text",
                "default-name",
                "basic",
                false));
        JSONArray sections = new JSONArray();
        sections.add(GovernancePanelFormHelper.section("basic", "Basic", "Section hint"));

        JSONObject desc = GovernancePanelFormHelper.describe(
                fields,
                sections,
                JSONObject.of("name", "Alice"),
                List.of(GovernancePanelFormHelper.fieldError("/name", "required", "Name is required")),
                "/panel/governance/users/save",
                JSONObject.of("type", "object"));

        assertEquals(1, desc.getJSONArray("fields").size());
        assertEquals("Warning text", desc.getJSONArray("fields").getJSONObject(0).getString("warning"));
        assertEquals("default-name", desc.getJSONArray("fields").getJSONObject(0).getString("defaultValue"));
        assertEquals("basic", desc.getJSONArray("fields").getJSONObject(0).getString("section"));
        assertEquals(1, desc.getJSONArray("errors").size());
        assertEquals("/name", desc.getJSONArray("errors").getJSONObject(0).getString("field"));
    }

    @Test
    void everyGovernancePanelControllerEndpointDeclaresAManagementOperation() {
        var endpoints = Arrays.stream(GovernancePanelController.class.getDeclaredMethods())
                .filter(method -> AnnotatedElementUtils.hasAnnotation(method, RequestMapping.class))
                .toList();
        assertFalse(endpoints.isEmpty(), "Expected governance panel endpoints");
        for (var endpoint : endpoints) {
            var operation = AnnotatedElementUtils.findMergedAnnotation(endpoint, ManagementEndpoint.class);
            assertNotNull(operation, () -> "Missing management operation for " + endpoint.getName());
            assertFalse(operation.value().isBlank(), () -> "Empty management operation for " + endpoint.getName());
        }
    }

    @Test
    void neutralizesCsvFormulasAndSelectsSingleValidationMessage() {
        assertEquals("'=SUM(A1)", GovernancePanelFormHelper.csvSafeCell("=SUM(A1)"));
        assertEquals("'+cmd", GovernancePanelFormHelper.csvSafeCell("+cmd"));
        assertEquals("'-1+1", GovernancePanelFormHelper.csvSafeCell("-1+1"));
        assertEquals("'@evil", GovernancePanelFormHelper.csvSafeCell("@evil"));
        assertEquals("normal", GovernancePanelFormHelper.csvSafeCell("normal"));
        assertEquals("-raw_key", GovernancePanelFormHelper.csvCell("-raw_key"));

        var single = List.of(GovernancePanelFormHelper.fieldError("/loginCode", "already_exists", "Duplicate login"));
        assertEquals("Duplicate login", GovernancePanelFormHelper.validationMessage(single, "Fallback"));
        var multiple = List.of(
                GovernancePanelFormHelper.fieldError("/loginCode", "required", "A"),
                GovernancePanelFormHelper.fieldError("/userName", "required", "B"));
        assertEquals("Fallback", GovernancePanelFormHelper.validationMessage(multiple, "Fallback"));
    }

    @Test
    void onlyCreateDescribesPasswordAndResetRejectsWeakValues() {
        UserSvc userSvc = mock(UserSvc.class);
        RoleSvc roleSvc = mock(RoleSvc.class);
        SysUserDao users = mock(SysUserDao.class);
        SysDomainMembershipDao memberships = mock(SysDomainMembershipDao.class);
        UserGovernancePanelSvc svc = new UserGovernancePanelSvc(
                userSvc, roleSvc, mock(UserPermissionSvc.class), mock(io.ontomato.dataengine.service.authorization.AuthorizationPolicies.class),
                mock(RoleGovernancePanelSvc.class), users, mock(SysRoleDao.class),
                mock(SysDomainDao.class), memberships, mock(TransactionTemplate.class));
        SysUser user = new SysUser();
        user.setId("u1");
        user.setActive(1);
        user.setLoginCode("alice");
        user.setUserName("Alice");
        user.setLoginPasswd("stored-password-hash");
        when(users.getById("u1")).thenReturn(user);
        when(memberships.queryList(any())).thenReturn(List.of(new SysDomainMembership()));
        GovernancePanelCopy copy = GovernancePanelCopy.of("en");
        String entered = "FixturePassword!";
        JSONObject draft = JSONObject.of("loginPasswd", entered);

        JSONObject create = svc.form("d1", null, draft, null, copy);
        JSONObject passwordField = create.getJSONArray("fields").stream()
                .map(JSONObject.class::cast)
                .filter(field -> "/loginPasswd".equals(field.getString("path")))
                .findFirst().orElseThrow();
        assertTrue(passwordField.getJSONObject("control").getBooleanValue("secret"));
        JSONObject schema = create.getJSONObject("save").getJSONObject("bodySchema")
                .getJSONObject("properties").getJSONObject("loginPasswd");
        assertEquals("password", schema.getString("format"));
        assertTrue(schema.getBooleanValue("x-secret"));
        assertFalse(create.toJSONString().contains(entered));
        String edit = svc.form("d1", "u1", draft, null, copy).toJSONString();
        assertFalse(edit.contains("loginPasswd"));
        assertFalse(edit.contains(entered));
        assertFalse(edit.contains("stored-password-hash"));

        assertThrows(GovernancePanelRefusal.class, () -> svc.resetPassword("d1", "u1", "weak", copy));
        io.ontomato.dataengine.core.utils.AuthCryptoTestSupport.installEphemeral();
        assertEquals(JSONObject.of("id", "u1"), svc.resetPassword("d1", "u1", entered, copy));
        ArgumentCaptor<String> encrypted = ArgumentCaptor.forClass(String.class);
        verify(userSvc).resetUserPasswdByAdmin(eq("u1"), encrypted.capture(), eq("d1"));
        assertNotEquals(entered, encrypted.getValue());
        assertEquals(entered, UserEncryptUtil.decrypt(encrypted.getValue()));
    }

    @Test
    void batchContainsKeysOnlyInCsvAndQueryMatchesLoginCode() {
        UserSvc userSvc = mock(UserSvc.class);
        RoleSvc roleSvc = mock(RoleSvc.class);
        UserPermissionSvc userPermissionSvc = mock(UserPermissionSvc.class);
        ApplicationRegistry appRegistry = mock(ApplicationRegistry.class);
        SysUserDao userDao = mock(SysUserDao.class);
        SysRoleDao roleDao = mock(SysRoleDao.class);
        SysDomainDao domainDao = mock(SysDomainDao.class);
        SysDomainMembershipDao membershipDao = mock(SysDomainMembershipDao.class);
        TransactionTemplate transactions = mock(TransactionTemplate.class);

        UserGovernancePanelSvc svc = new UserGovernancePanelSvc(
                userSvc, roleSvc, userPermissionSvc, mock(io.ontomato.dataengine.service.authorization.AuthorizationPolicies.class),
                mock(RoleGovernancePanelSvc.class), userDao, roleDao,
                domainDao, membershipDao, transactions);

        SysDomainMembership m1 = new SysDomainMembership();
        m1.setDomainId("d1");
        m1.setUserId("u1");
        m1.setIsAdmin(0);
        SysDomainMembership m2 = new SysDomainMembership();
        m2.setDomainId("d1");
        m2.setUserId("u2");
        m2.setIsAdmin(0);
        when(membershipDao.queryList(any())).thenReturn(List.of(m1, m2));

        SysUser u1 = new SysUser();
        u1.setId("u1");
        u1.setLoginCode("alice_ops");
        u1.setUserName("=Alice");
        u1.setActive(1);
        SysUser u2 = new SysUser();
        u2.setId("u2");
        u2.setLoginCode("bob_dev");
        u2.setUserName("Bob");
        u2.setActive(1);
        when(userDao.getByIds(any())).thenReturn(List.of(u1, u2));
        when(userDao.queryList(any())).thenReturn(List.of(u1, u2));
        when(roleSvc.getUserRoles(any(), eq("d1"))).thenReturn(Map.of());
        when(userSvc.getPermissionAttributes(any(), eq("d1"))).thenReturn(Map.of());

        SysDomain domain = new SysDomain();
        domain.setId("d1");
        domain.setName("Default");
        when(domainDao.getById("d1")).thenReturn(domain);
        when(userSvc.issueApiKeyBatch(eq(List.of("u1", "u2")), eq(false), eq("d1")))
                .thenReturn(List.of(
                        new ApiKeyBatchResult("u1", "alice_ops", true, "otm_new"),
                        new ApiKeyBatchResult("u2", "bob_dev", false, null)));

        User administrator = mock(User.class);
        when(administrator.getId()).thenReturn("org-admin");
        var organization = new UserOrganizationAuthorization(List.of(), List::of, Set.of(), Map.of());
        when(userPermissionSvc.resolveRoles("org-admin", "d1"))
                .thenReturn(new RoleResolution(Set.of("admin-role"), Set.of(), organization, true));

        JSONObject batch = svc.issueApiKeyBatch("d1", "all", null, false, administrator, GovernancePanelCopy.of("en"));
        assertEquals(1, batch.getIntValue("issuedCount"));
        assertEquals(1, batch.getIntValue("skippedCount"));
        assertEquals(List.of("u1"), batch.getList("issuedUserIds", String.class));
        JSONObject download = batch.getJSONObject("csv");
        assertEquals("text/csv;charset=utf-8", download.getString("contentType"));
        String csv = download.getString("content");
        assertTrue(csv.contains("alice_ops,'=Alice,Issued,otm_new"));
        assertTrue(csv.contains("bob_dev,Bob,Skipped,\r\n"));
        batch.remove("csv");
        assertFalse(batch.toJSONString().contains("otm_new"));

        JSONObject byLoginCode = svc.query("d1", "alice_ops", 1, 10, GovernancePanelCopy.of("en"));
        assertEquals(1L, byLoginCode.getLongValue("total"));
        assertEquals("u1", byLoginCode.getJSONArray("rows").getJSONObject(0).getString("primaryKey"));
    }

    @Test
    void organizationFormsTolerateNullDraftAndMatchOriginalFieldLayout() {
        OrganizationSvc orgSvc = mock(OrganizationSvc.class);
        SysDomainMembershipDao membershipDao = mock(SysDomainMembershipDao.class);
        SysUserDao userDao = mock(SysUserDao.class);
        SysRoleDao roleDao = mock(SysRoleDao.class);

        SysOrgUnit root = new SysOrgUnit();
        root.setId("org-root");
        root.setDomainId("d1");
        root.setParentId(SystemUtils.ROOT_PARENT_ID);
        root.setName("学院");
        root.setCode("root-code");
        root.setSort(0);

        SysOrgUnit child = new SysOrgUnit();
        child.setId("org-child");
        child.setDomainId("d1");
        child.setParentId("org-root");
        child.setName("平台组");
        child.setSort(1);

        SysOrgRoleGrant inheritedGrant = new SysOrgRoleGrant();
        inheritedGrant.setDomainId("d1");
        inheritedGrant.setGrantType(SysOrgRoleGrant.SUBTREE);
        inheritedGrant.setSourceId("org-root");
        inheritedGrant.setRoleId("role-1");

        SysRole role = new SysRole();
        role.setId("role-1");
        role.setRoleName("管理员");

        SysOrgPosition pos = new SysOrgPosition();
        pos.setId("pos-1");
        pos.setDomainId("d1");
        pos.setOrgId("org-root");
        pos.setName("设备管理员");

        when(orgSvc.getSnapshot("d1")).thenReturn(new OrganizationSnapshot(
                List.of(root, child), List.of(), List.of(pos), List.of(), List.of(inheritedGrant), List.of()));
        when(membershipDao.queryList(any())).thenReturn(List.of());
        when(roleDao.queryList(any())).thenReturn(List.of(role));

        OrganizationGovernancePanelSvc svc = new OrganizationGovernancePanelSvc(orgSvc, membershipDao, userDao, roleDao);
        GovernancePanelCopy copy = GovernancePanelCopy.of("zh-CN");

        // 组织树节点不返回 subtitle，避免编码挤占名称；编码保留在 fields.code 供右侧页头展示
        JSONArray listedUnits = svc.listUnits("d1", copy);
        assertEquals(2, listedUnits.size());
        assertNull(listedUnits.getJSONObject(0).get("subtitle"));
        assertEquals("root-code", listedUnits.getJSONObject(0).getJSONObject("fields").getString("code"));

        // 初次打开弹窗时前端不传 values（draft == null），所有组织表单均不得抛出 NPE
        JSONObject createUnit = svc.unitCreateForm("d1", "org-root", null, copy);
        List<String> createPaths = createUnit.getJSONArray("fields").stream()
                .map(JSONObject.class::cast)
                .map(f -> f.getString("path"))
                .toList();
        assertEquals(List.of("/name", "/parentId", "/description", "/sort"), createPaths);

        JSONObject editRoot = svc.unitForm("d1", "org-root", null, copy);
        List<String> editPaths = editRoot.getJSONArray("fields").stream()
                .map(JSONObject.class::cast)
                .map(f -> f.getString("path"))
                .toList();
        assertEquals(List.of("/name", "/code", "/parentId", "/description", "/sort"), editPaths);
        JSONObject parentField = editRoot.getJSONArray("fields").getJSONObject(2);
        assertTrue(parentField.getBooleanValue("readOnly"), "编辑根组织时上级组织必须只读");
        JSONObject sortField = editRoot.getJSONArray("fields").getJSONObject(4);
        assertEquals("number", sortField.getJSONObject("control").getString("kind"));
        assertEquals("stepper", sortField.getJSONObject("control").getString("presentation"));

        JSONObject createPos = svc.positionCreateForm("d1", "org-root", null, copy);
        assertEquals("org-root", createPos.getJSONObject("values").getString("orgId"));
        JSONObject editPos = svc.positionForm("d1", "pos-1", null, copy);
        assertEquals("设备管理员", editPos.getJSONObject("values").getString("name"));
        JSONObject grantForm = svc.grantForm("d1", SysOrgRoleGrant.ORGANIZATION + ":org-root", null, copy);
        assertNotNull(grantForm.getJSONObject("values"));

        JSONArray mergedGrants = svc.unitGrants("d1", "org-child", copy);
        assertEquals(3, mergedGrants.size());
        JSONObject direct = mergedGrants.getJSONObject(0);
        assertEquals(false, direct.getJSONObject("fields").getBoolean("inherited"));
        assertEquals("org-child", direct.getJSONObject("fields").getJSONObject("sourceUnit").getString("primaryKey"));
        JSONObject inherited = mergedGrants.getJSONObject(2);
        assertEquals(true, inherited.getJSONObject("fields").getBoolean("inherited"));
        assertEquals("org-root", inherited.getJSONObject("fields").getJSONObject("sourceUnit").getString("primaryKey"));
        JSONObject recipientDisplay = inherited.getJSONObject("fields").getJSONObject("recipientDisplay").getJSONObject("value");
        assertEquals(true, recipientDisplay.getBoolean("inherited"));
        assertEquals("学院", recipientDisplay.getString("source"));
    }

    @Test
    void userFormOmitsDuplicateAccountSectionWarningHint() {
        UserGovernancePanelSvc svc = new UserGovernancePanelSvc(
                mock(UserSvc.class), mock(RoleSvc.class), mock(UserPermissionSvc.class), mock(io.ontomato.dataengine.service.authorization.AuthorizationPolicies.class),
                mock(RoleGovernancePanelSvc.class), mock(SysUserDao.class), mock(SysRoleDao.class),
                mock(SysDomainDao.class), mock(SysDomainMembershipDao.class), mock(TransactionTemplate.class));
        JSONObject create = svc.form("d1", null, null, null, GovernancePanelCopy.of("zh-CN"));
        JSONObject accountSection = create.getJSONArray("sections").getJSONObject(0);
        assertEquals("account", accountSection.getString("key"));
        assertNull(accountSection.getString("hint"));
    }
}
