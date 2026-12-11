package io.ontomato.dataengine.service.sys.panel;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.applications.ApplicationCatalogueForm;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.workflow.Workflow;
import io.ontomato.dataengine.controller.BussinessKnowledgeForm;
import io.ontomato.dataengine.controller.WorkflowPanelForm;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.db.jdbc.TableDesc;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.WorkflowDao;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.dao.sys.SysDomainMembershipDao;
import io.ontomato.dataengine.dao.sys.SysOrgPosition;
import io.ontomato.dataengine.dao.sys.SysOrgRoleGrantDao;
import io.ontomato.dataengine.dao.sys.SysOrgUnit;
import io.ontomato.dataengine.dao.sys.SysPermissionAttrSource;
import io.ontomato.dataengine.dao.sys.SysPermissionAttrSourceDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dao.sys.SysUserDao;
import io.ontomato.dataengine.dao.sys.SysUserPermissionAttr;
import io.ontomato.dataengine.dao.sys.SysUserPermissionAttrDao;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.service.ActionForm;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.DslService;
import io.ontomato.dataengine.service.FunctionForm;
import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.KnowledgeTagConfig;
import io.ontomato.dataengine.service.MetricViewForm;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ObjectPermissionService;
import io.ontomato.dataengine.service.impl.LangServiceImpl;
import io.ontomato.dataengine.service.sys.OrganizationSvc;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.RoleSvc;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.OrganizationSnapshot;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource;
import io.ontomato.dataengine.service.sys.impl.MemberPermissionPolicyDirectory;
import io.ontomato.dataengine.service.sys.impl.PermissionAttributeSources;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.transaction.support.TransactionTemplate;

/**
 * Automated gate guarding R51:
 * 1. Every Java governance form field backed by a bounded VARCHAR(N) storage column must declare a
 *    positive maxLength in both valueSchema and (for text controls) control, never exceeding the
 *    actual database column width extracted from TableDesc or DAO DDL.
 * 2. Owner write/form validation must reject maxLength + 1 characters with field-level
 *    {@code value_too_long} in localized copy before touching storage.
 */
class JavaGovernanceFormMaxLengthGateTest {

    private static final List<String> SUPPORTED_LOCALES =
            List.of("en", "zh-CN", "zh-TW", "ja", "de", "fr", "it", "ar");
    private static final Path MAIN_JAVA = Path.of("src/main/java/io/ontomato/dataengine");
    private static final Pattern VARCHAR_TYPE = Pattern.compile("VARCHAR\\((\\d+)\\)", Pattern.CASE_INSENSITIVE);

    private static LangServiceImpl langService;
    private static KnowledgeTagConfig knowledgeTagConfig;

    @BeforeAll
    static void loadLanguagePacks() throws Exception {
        langService = new LangServiceImpl();
        Map<String, JSONArray> packs = new HashMap<>();
        for (String locale : SUPPORTED_LOCALES) {
            packs.put(locale, JSON.parseArray(Files.readString(Path.of("conf-defaults/lang/" + locale + ".json"))));
        }
        ReflectionTestUtils.setField(langService, "langMap", packs);
        knowledgeTagConfig = new KnowledgeTagConfig(
                JSON.parseObject(Files.readString(Path.of("conf-defaults/business-knowledge.json"))));
    }

    @Test
    void allEightLocalesHaveLocalizedValueTooLongCopy() {
        for (String locale : SUPPORTED_LOCALES) {
            String langMsg = PanelFormFields.valueTooLongMessage(langService, locale, 500);
            assertTrue(langMsg.contains("500"), "PanelForm.error.valueTooLong missing {max} for " + locale);
            assertFalse(langMsg.contains("{max}"), "Unreplaced placeholder for " + locale);

            String govMsg = GovernancePanelCopy.of(locale).format("common.error.valueTooLong", Map.of("max", 255));
            assertTrue(govMsg.contains("255"), "governance_panel common.error.valueTooLong missing {max} for " + locale);
            assertFalse(govMsg.contains("{max}"), "Unreplaced placeholder in governance_panel for " + locale);

            ApplicationCatalogueForm appForm = new ApplicationCatalogueForm(Locale.forLanguageTag(locale));
            JSONObject invalidApp = JSONObject.of(
                    "names", JSONObject.of("en", "Demo"),
                    "descriptions", JSONObject.of("en", "Desc"),
                    "icon", "x".repeat(ApplicationCatalogueForm.ICON_MAX_LENGTH + 1));
            JSONObject described = appForm.identity(JSONObject.of("id", "app-1"), invalidApp);
            JSONArray errors = described.getJSONArray("errors");
            assertEquals(1, errors.size(), "Expected icon length error for " + locale);
            Object rawErr = errors.get(0);
            ObjectNode err = (ObjectNode) rawErr;
            assertEquals("/icon", err.get("field").asText());
            assertEquals("value_too_long", err.get("code").asText());
            assertTrue(err.get("message").asText().contains("64"), "Missing max 64 for " + locale);
        }

        // Level-1 Chinese validation must not leak raw English copy.
        assertEquals("最多 500 个字符。", PanelFormFields.valueTooLongMessage(langService, "zh-CN", 500));
        assertEquals("最多 255 个字符。",
                GovernancePanelCopy.of("zh-CN").format("common.error.valueTooLong", Map.of("max", 255)));
    }

    @Test
    void allBoundedJavaGovernanceFormFieldsDeclareMaxLengthWithinStorageWidth() throws Exception {
        // 1. BusinessKnowledge: knowledgeindex.knowledge_title VARCHAR(500)
        int knowledgeTitleWidth = ddlColumnWidth(MAIN_JAVA.resolve("dao/KnowledgeDao.java"), "knowledge_title");
        JSONObject knowledgeForm = BussinessKnowledgeForm.describe(
                "en", "d1", Map.of("target", Map.of("kind", "draft")),
                mock(KnowledgeService.class), langService, knowledgeTagConfig);
        assertFieldMaxLengthWithin(knowledgeForm, "/knowledgeTitle", knowledgeTitleWidth, true);

        // 2. Function: function.name VARCHAR(255)
        int functionNameWidth = ddlColumnWidth(MAIN_JAVA.resolve("dao/FunctionDao.java"), "name");
        JSONObject functionForm = FunctionForm.describe(
                FunctionForm.defaultValues(), List.of(), false, null, null, "en", langService);
        assertFieldMaxLengthWithin(functionForm, "/name", functionNameWidth, true);

        // 3. Action: action.name VARCHAR(255), function.name VARCHAR(255)
        int actionNameWidth = ddlColumnWidth(MAIN_JAVA.resolve("dao/ActionDao.java"), "name");
        JSONObject actionForm = ActionForm.describe(
                ActionForm.defaultValues(), List.of(), null, null, true, new JSONArray(), "en", langService);
        assertFieldMaxLengthWithin(actionForm, "/name", actionNameWidth, true);
        assertFieldMaxLengthWithin(actionForm, "/function/name", functionNameWidth, true);

        // 4. MetricView: metric_view.name VARCHAR(255), function.name VARCHAR(255)
        int metricNameWidth = ddlColumnWidth(MAIN_JAVA.resolve("dao/MetricViewSchema.java"), "name");
        JSONObject metricForm = MetricViewForm.describe(
                MetricViewForm.defaults(), List.of(), null, "en", langService);
        assertFieldMaxLengthWithin(metricForm, "/name", metricNameWidth, true);
        assertFieldMaxLengthWithin(metricForm, "/function/name", functionNameWidth, true);

        // 5. Workflow: workflow.name VARCHAR(255), workflow.run_class_name VARCHAR(255)
        int workflowNameWidth = ddlColumnWidth(MAIN_JAVA.resolve("dao/WorkflowDao.java"), "name");
        int workflowRunClassWidth = ddlColumnWidth(MAIN_JAVA.resolve("dao/WorkflowDao.java"), "run_class_name");
        JSONObject workflowForm = WorkflowPanelForm.describe(
                langService, "en",
                JSONObject.of("actions", new JSONArray(), "subjects", new JSONArray()),
                null, null);
        assertFieldMaxLengthWithin(workflowForm, "/name", workflowNameWidth, true);
        assertNestedFieldMaxLengthWithin(workflowForm, "/runContract", "/className", workflowRunClassWidth, true);

        // 6. Application: sys_application.icon VARCHAR(64)
        int appIconWidth = ddlColumnWidth(MAIN_JAVA.resolve("applications/ApplicationCatalogUpgrade.java"), "icon");
        ApplicationCatalogueForm appForm = new ApplicationCatalogueForm(Locale.ENGLISH);
        JSONObject appIdentityForm = appForm.identity(
                JSONObject.of("id", "app-1", "names", JSONObject.of("en", "A"),
                        "descriptions", JSONObject.of("en", "D"), "icon", "pages"),
                null);
        assertFieldMaxLengthWithin(appIdentityForm, "/icon", appIconWidth, false);
        JSONObject appCreateForm = appForm.create("app-new", null, key -> null);
        assertNestedFieldMaxLengthWithin(appCreateForm, "/declaration", "/icon", appIconWidth, false);

        // 7. Organization Unit & Position: sys_org_unit.(name, code), sys_org_position.name
        int orgUnitNameWidth = entityColumnWidth(SysOrgUnit.class, "name");
        int orgUnitCodeWidth = entityColumnWidth(SysOrgUnit.class, "code");
        int orgPosNameWidth = entityColumnWidth(SysOrgPosition.class, "name");
        OrganizationGovernancePanelSvc orgSvc = orgPanelSvcWithUnit();
        GovernancePanelCopy enCopy = GovernancePanelCopy.of("en");
        JSONObject orgUnitEditForm = orgSvc.unitForm("d1", "org-1", null, enCopy);
        assertFieldMaxLengthWithin(orgUnitEditForm, "/name", orgUnitNameWidth, true);
        assertFieldMaxLengthWithin(orgUnitEditForm, "/code", orgUnitCodeWidth, true);
        JSONObject orgPosCreateForm = orgSvc.positionCreateForm("d1", "org-1", null, enCopy);
        assertFieldMaxLengthWithin(orgPosCreateForm, "/name", orgPosNameWidth, true);

        // 8. Role: sys_role.role_name
        int roleNameWidth = entityColumnWidth(SysRole.class, "role_name");
        RoleGovernancePanelSvc roleSvc = rolePanelSvc();
        JSONObject roleForm = roleSvc.form("d1", null, null, enCopy);
        assertFieldMaxLengthWithin(roleForm, "/roleName", roleNameWidth, true);

        // 9. PermissionPolicy: sys_post.post_name
        int postNameWidth = entityColumnWidth(SysPost.class, "post_name");
        PermissionPolicyGovernancePanelSvc policySvc = policyPanelSvc();
        User actor = mock(User.class);
        when(actor.getId()).thenReturn("actor-1");
        when(actor.getDomainId()).thenReturn("d1");
        JSONObject policyForm = policySvc.form(actor, null, null, null, enCopy);
        assertFieldMaxLengthWithin(policyForm, "/postName", postNameWidth, true);

        // 10. User/Member: sys_user.(login_code, user_name, mobile_number, email, ims_adress),
        //     sys_user_permission_attr.attr_name
        UserGovernancePanelSvc userSvc = userPanelSvc();
        JSONObject userForm = userSvc.form("d1", null, null, "viewer", enCopy);
        assertFieldMaxLengthWithin(userForm, "/loginCode", entityColumnWidth(SysUser.class, "login_code"), true);
        assertFieldMaxLengthWithin(userForm, "/userName", entityColumnWidth(SysUser.class, "user_name"), true);
        assertFieldMaxLengthWithin(userForm, "/mobileNumber", entityColumnWidth(SysUser.class, "mobile_number"), true);
        assertFieldMaxLengthWithin(userForm, "/email", entityColumnWidth(SysUser.class, "email"), true);
        assertFieldMaxLengthWithin(userForm, "/imsAdress", entityColumnWidth(SysUser.class, "ims_adress"), true);
        assertArrayItemFieldMaxLengthWithin(
                userForm, "/permissionAttributes", "/name",
                entityColumnWidth(SysUserPermissionAttr.class, "attr_name"), true);

        // 11. PermissionAttribute: sys_permission_attr_source.attr_name
        int attrNameWidth = entityColumnWidth(SysPermissionAttrSource.class, "attr_name");
        PermissionAttributeGovernancePanelSvc attrSvc = permissionAttrPanelSvc();
        JSONObject attrForm = attrSvc.createForm("d1", "actor", null, enCopy);
        assertFieldMaxLengthWithin(attrForm, "/attrName", attrNameWidth, true);
    }

    @Test
    void overlongInputsAreRejectedWithFieldLevelValueTooLongBeforePersistence() {
        // BusinessKnowledge
        OwnerFieldRefusal knowledgeRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> BussinessKnowledgeForm.requireValidTitle("a".repeat(501), "zh-CN", langService));
        assertSingleFieldTooLong(knowledgeRefusal.errors(), "/knowledgeTitle", "最多 500 个字符。");
        List<ObjectNode> knowledgeDraftErrors = BussinessKnowledgeForm.fieldErrors(
                JSONObject.of("knowledgeTitle", "a".repeat(501)), "zh-CN", langService);
        assertSingleFieldTooLong(knowledgeDraftErrors, "/knowledgeTitle", "最多 500 个字符。");

        // Function
        Function fn = new Function();
        fn.setName("f".repeat(256));
        OwnerFieldRefusal fnRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> FunctionForm.requireValidLengths(fn, "", "zh-CN", langService));
        assertSingleFieldTooLong(fnRefusal.errors(), "/name", "最多 255 个字符。");
        JSONObject fnDraft = FunctionForm.defaultValues().fluentPut("name", "f".repeat(256));
        assertHasFieldTooLong(FunctionForm.fieldErrors(fnDraft, "zh-CN", langService), "/name");

        // Action (both action /name and embedded /function/name)
        Action action = new Action();
        action.setName("a".repeat(256));
        OwnerFieldRefusal actionNameRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> ActionForm.requireValidLengths(action, "zh-CN", langService));
        assertSingleFieldTooLong(actionNameRefusal.errors(), "/name", "最多 255 个字符。");
        action.setName("ok");
        action.setFunction(fn);
        OwnerFieldRefusal actionFnRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> ActionForm.requireValidLengths(action, "zh-CN", langService));
        assertSingleFieldTooLong(actionFnRefusal.errors(), "/function/name", "最多 255 个字符。");

        // MetricView (both /name and /function/name)
        MetricView metric = new MetricView();
        metric.setName("m".repeat(256));
        OwnerFieldRefusal metricNameRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> MetricViewForm.requireValidLengths(metric, "zh-CN", langService));
        assertSingleFieldTooLong(metricNameRefusal.errors(), "/name", "最多 255 个字符。");
        metric.setName("ok");
        metric.setFunction(fn);
        OwnerFieldRefusal metricFnRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> MetricViewForm.requireValidLengths(metric, "zh-CN", langService));
        assertSingleFieldTooLong(metricFnRefusal.errors(), "/function/name", "最多 255 个字符。");

        // Workflow (both /name and /runContract/className)
        Workflow wf = new Workflow();
        wf.setName("w".repeat(256));
        OwnerFieldRefusal wfNameRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> WorkflowPanelForm.requireValidLengths(wf, "zh-CN", langService));
        assertSingleFieldTooLong(wfNameRefusal.errors(), "/name", "最多 255 个字符。");
        wf.setName("ok");
        wf.setRunClassName("c".repeat(256));
        OwnerFieldRefusal wfClassRefusal = assertThrows(OwnerFieldRefusal.class,
                () -> WorkflowPanelForm.requireValidLengths(wf, "zh-CN", langService));
        assertSingleFieldTooLong(wfClassRefusal.errors(), "/runContract/className", "最多 255 个字符。");

        // Organization Unit & Position (validateUnitForm / validatePositionForm via form draft)
        GovernancePanelCopy zhCopy = GovernancePanelCopy.of("zh-CN");
        OrganizationGovernancePanelSvc orgSvc = orgPanelSvcWithUnit();
        JSONObject orgUnitDraft = orgSvc.unitForm("d1", "org-1",
                JSONObject.of("name", "o".repeat(101), "code", "c".repeat(256), "description", "d".repeat(1001)),
                zhCopy);
        assertHasFieldTooLong(orgUnitDraft.getJSONArray("errors"), "/name");
        assertHasFieldTooLong(orgUnitDraft.getJSONArray("errors"), "/code");
        assertHasFieldTooLong(orgUnitDraft.getJSONArray("errors"), "/description");

        JSONObject orgPosDraft = orgSvc.positionCreateForm("d1", "org-1",
                JSONObject.of("name", "p".repeat(101), "description", "d".repeat(1001)),
                zhCopy);
        assertHasFieldTooLong(orgPosDraft.getJSONArray("errors"), "/name");
        assertHasFieldTooLong(orgPosDraft.getJSONArray("errors"), "/description");

        // User/Member
        UserGovernancePanelSvc userSvc = userPanelSvc();
        JSONObject userDraft = userSvc.form("d1", null,
                JSONObject.of(
                        "loginCode", "u".repeat(101),
                        "userName", "n".repeat(101),
                        "mobileNumber", "1".repeat(51),
                        "email", "a".repeat(115) + "@ex.com",
                        "imsAdress", "i".repeat(121),
                        "notes", "x".repeat(501),
                        "permissionAttributes", JSONArray.of(JSONObject.of("name", "k".repeat(101), "values", JSONArray.of("v")))),
                "viewer",
                zhCopy);
        JSONArray userErrors = userDraft.getJSONArray("errors");
        assertHasFieldTooLong(userErrors, "/loginCode");
        assertHasFieldTooLong(userErrors, "/userName");
        assertHasFieldTooLong(userErrors, "/mobileNumber");
        assertHasFieldTooLong(userErrors, "/email");
        assertHasFieldTooLong(userErrors, "/imsAdress");
        assertHasFieldTooLong(userErrors, "/notes");
        assertHasFieldTooLong(userErrors, "/permissionAttributes/0/name");

        // PermissionAttribute
        SysPermissionAttrSourceDao sourceDao = mock(SysPermissionAttrSourceDao.class);
        SysUserPermissionAttrDao storedDao = mock(SysUserPermissionAttrDao.class);
        AdminService adminService = mock(AdminService.class);
        when(adminService.getJSONRule("d1")).thenReturn(Map.of("classDef", List.of()));
        @SuppressWarnings("unchecked")
        ObjectProvider<UserPermissionSvc> provider = mock(ObjectProvider.class);
        PermissionAttributeSources sources = new PermissionAttributeSources(
                sourceDao, storedDao, adminService, mock(DslService.class), mock(TransactionTemplate.class), provider);
        List<ObjectNode> attrErrors = sources.problems(
                new PermissionAttributeSource("a".repeat(101), "cls", "m", "loginCode", "v", "exact"),
                true, "d1", zhCopy);
        assertHasFieldTooLong(attrErrors, "/attrName");
        verifyNoInteractions(sourceDao);
    }

    private static int entityColumnWidth(Class<? extends Entity> entityClass, String columnName) {
        TableDesc desc = new TableDesc(entityClass);
        TableDesc.ColumnInfo col = desc.getColumns().stream()
                .filter(c -> columnName.equalsIgnoreCase(c.columnName()))
                .findFirst()
                .orElseThrow(() -> new AssertionError(entityClass.getSimpleName() + " missing column " + columnName));
        Matcher m = VARCHAR_TYPE.matcher(col.dbType());
        assertTrue(m.find(), entityClass.getSimpleName() + "." + columnName + " is not VARCHAR: " + col.dbType());
        return Integer.parseInt(m.group(1));
    }

    private static int ddlColumnWidth(Path javaSource, String columnName) throws Exception {
        String source = Files.readString(javaSource);
        Pattern pattern = Pattern.compile(
                "\\b" + Pattern.quote(columnName) + "\\s+VARCHAR\\((\\d+)\\)",
                Pattern.CASE_INSENSITIVE);
        Matcher m = pattern.matcher(source);
        assertTrue(m.find(), "Column " + columnName + " VARCHAR(N) not found in " + javaSource);
        return Integer.parseInt(m.group(1));
    }

    private static void assertFieldMaxLengthWithin(
            JSONObject form, String path, int columnWidth, boolean expectTextControl) {
        JSONObject field = findField(form.getJSONArray("fields"), path);
        assertMaxLength(field, path, columnWidth, expectTextControl);
    }

    private static void assertNestedFieldMaxLengthWithin(
            JSONObject form, String parentPath, String childPath, int columnWidth, boolean expectTextControl) {
        JSONObject parent = findField(form.getJSONArray("fields"), parentPath);
        JSONArray childFields = parent.getJSONObject("control").getJSONArray("fields");
        JSONObject child = findField(childFields, childPath);
        assertMaxLength(child, parentPath + childPath, columnWidth, expectTextControl);
    }

    private static void assertArrayItemFieldMaxLengthWithin(
            JSONObject form, String arrayPath, String itemPath, int columnWidth, boolean expectTextControl) {
        JSONObject arrayField = findField(form.getJSONArray("fields"), arrayPath);
        JSONArray itemFields = arrayField.getJSONObject("control").getJSONArray("itemFields");
        JSONObject itemField = findField(itemFields, itemPath);
        assertMaxLength(itemField, arrayPath + "/*" + itemPath, columnWidth, expectTextControl);
    }

    private static void assertMaxLength(JSONObject field, String label, int columnWidth, boolean expectTextControl) {
        JSONObject schema = field.getJSONObject("valueSchema");
        Integer schemaMax = extractSchemaMaxLength(schema);
        assertNotNull(schemaMax, label + " must declare valueSchema.maxLength (column width " + columnWidth + ")");
        assertTrue(schemaMax > 0 && schemaMax <= columnWidth,
                label + " valueSchema.maxLength=" + schemaMax + " exceeds column width " + columnWidth);
        if (expectTextControl) {
            JSONObject control = field.getJSONObject("control");
            assertEquals("text", control.getString("kind"), label + " expected text control");
            Integer controlMax = control.getInteger("maxLength");
            assertNotNull(controlMax, label + " must declare control.maxLength");
            assertEquals(schemaMax, controlMax, label + " control.maxLength must match valueSchema.maxLength");
        }
    }

    private static Integer extractSchemaMaxLength(JSONObject schema) {
        if (schema == null) return null;
        Integer direct = schema.getInteger("maxLength");
        if (direct != null) return direct;
        JSONArray anyOf = schema.getJSONArray("anyOf");
        if (anyOf != null) {
            for (int i = 0; i < anyOf.size(); i++) {
                Integer nested = extractSchemaMaxLength(anyOf.getJSONObject(i));
                if (nested != null) return nested;
            }
        }
        return null;
    }

    private static JSONObject findField(JSONArray fields, String path) {
        assertNotNull(fields, "Form fields missing while looking for " + path);
        for (int i = 0; i < fields.size(); i++) {
            JSONObject item = fields.getJSONObject(i);
            if (path.equals(item.getString("path"))) return item;
        }
        throw new AssertionError("Field not found: " + path);
    }

    private static void assertSingleFieldTooLong(List<ObjectNode> errors, String field, String expectedMessage) {
        assertEquals(1, errors.size(), "Expected one error on " + field + ", got " + errors);
        ObjectNode err = errors.get(0);
        assertEquals(field, err.get("field").asText());
        assertEquals("value_too_long", err.get("code").asText());
        assertEquals(expectedMessage, err.get("message").asText());
    }

    private static void assertHasFieldTooLong(List<?> errors, String field) {
        assertNotNull(errors, "Errors list missing for " + field);
        boolean found = errors.stream().anyMatch(item -> {
            String itemField;
            String itemCode;
            String itemMessage;
            if (item instanceof ObjectNode node) {
                itemField = node.path("field").asText();
                itemCode = node.path("code").asText();
                itemMessage = node.path("message").asText();
            } else if (item instanceof JSONObject obj) {
                itemField = obj.getString("field");
                itemCode = obj.getString("code");
                itemMessage = obj.getString("message");
            } else {
                return false;
            }
            return field.equals(itemField) && "value_too_long".equals(itemCode)
                    && itemMessage != null && !itemMessage.isBlank();
        });
        assertTrue(found, "Expected value_too_long error on " + field + ", got " + errors);
    }

    private static OrganizationGovernancePanelSvc orgPanelSvcWithUnit() {
        OrganizationSvc orgSvc = mock(OrganizationSvc.class);
        SysDomainMembershipDao membershipDao = mock(SysDomainMembershipDao.class);
        SysUserDao userDao = mock(SysUserDao.class);
        SysRoleDao roleDao = mock(SysRoleDao.class);
        SysOrgUnit unit = SysOrgUnit.builder()
                .id("org-1").domainId("d1").parentId("0").name("Root").code("org-root").sort(0).build();
        when(orgSvc.getSnapshot("d1")).thenReturn(new OrganizationSnapshot(
                List.of(unit), List.of(), List.of(), List.of(), List.of(), List.of()));
        when(membershipDao.queryList(any())).thenReturn(List.of());
        when(roleDao.queryList(any())).thenReturn(List.of());
        return new OrganizationGovernancePanelSvc(orgSvc, membershipDao, userDao, roleDao);
    }

    private static RoleGovernancePanelSvc rolePanelSvc() {
        SysDomainMembershipDao membershipDao = mock(SysDomainMembershipDao.class);
        SysPostDao postDao = mock(SysPostDao.class);
        when(membershipDao.queryList(any())).thenReturn(List.of());
        when(postDao.queryList(any())).thenReturn(List.of());
        return new RoleGovernancePanelSvc(
                mock(RoleSvc.class), mock(SysRoleDao.class), mock(SysRoleUserRltDao.class),
                mock(SysRolePostRltDao.class), mock(SysOrgRoleGrantDao.class), membershipDao,
                mock(SysUserDao.class), postDao, mock(TransactionTemplate.class),
                mock(ManagementOperations.class), mock(WorkflowStepGrantDao.class), mock(WorkflowDao.class),
                mock(JdbcAuthorizationStore.class), mock(SysDataPermissionDao.class),
                mock(PermissionPolicyObjectForm.class), mock(AdminService.class),
                mock(ObjectPermissionService.class));
    }

    private static PermissionPolicyGovernancePanelSvc policyPanelSvc() {
        return new PermissionPolicyGovernancePanelSvc(
                mock(PostSvc.class), mock(PermissionPolicyDataForm.class),
                mock(PermissionPolicyObjectForm.class), mock(AuthorizationService.class),
                mock(AuthorizationPolicies.class), mock(JdbcAuthorizationStore.class),
                mock(DomainMemberPolicy.class), mock(SysPostDao.class), mock(SysRoleDao.class),
                mock(SysRolePostRltDao.class), mock(SysDataPermissionDao.class),
                mock(WorkflowStepGrantDao.class), mock(ActionDao.class),
                mock(MemberPermissionPolicyDirectory.class), mock(ObjectPermissionService.class));
    }

    private static UserGovernancePanelSvc userPanelSvc() {
        SysRoleDao roleDao = mock(SysRoleDao.class);
        when(roleDao.queryList(any())).thenReturn(List.of());
        return new UserGovernancePanelSvc(
                mock(UserSvc.class), mock(RoleSvc.class), mock(UserPermissionSvc.class),
                mock(AuthorizationPolicies.class), mock(RoleGovernancePanelSvc.class),
                mock(SysUserDao.class), roleDao, mock(SysDomainDao.class),
                mock(SysDomainMembershipDao.class), mock(TransactionTemplate.class));
    }

    private static PermissionAttributeGovernancePanelSvc permissionAttrPanelSvc() {
        PermissionAttributeSources sources = mock(PermissionAttributeSources.class);
        when(sources.definerRefusal(any(), any(), any())).thenReturn(null);
        when(sources.sourceClasses("d1")).thenReturn(new HashMap<>());
        when(sources.problems(any(), any(Boolean.class), any(), any())).thenReturn(List.of());
        return new PermissionAttributeGovernancePanelSvc(sources);
    }
}
