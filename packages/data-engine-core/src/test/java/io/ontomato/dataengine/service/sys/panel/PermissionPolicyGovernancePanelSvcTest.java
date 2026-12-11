package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectGrant;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyKind;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.PolicyRef;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.RoleResolution;
import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.fieldError;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.clearInvocations;
import static org.mockito.Mockito.doAnswer;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.inOrder;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.verifyNoMoreInteractions;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationPanelUse;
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
import io.ontomato.dataengine.dao.sys.CSysPost;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRole;
import io.ontomato.dataengine.dao.sys.SysRoleDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.WorkflowStepGrantDao;
import io.ontomato.dataengine.schedules.PlatformTasks;
import io.ontomato.dataengine.schedules.TaskDefinition;
import io.ontomato.dataengine.schedules.TaskStore;
import io.ontomato.dataengine.service.sys.impl.MemberPermissionPolicyDirectory;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.agent.OntologyAgentLabels;
import io.ontomato.dataengine.service.agent.OntologyAgentStore;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.authorization.DomainMemberPolicy;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ObjectPermissionService;
import io.ontomato.dataengine.service.authorization.PolicyTypes;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.sys.PostPermissionSvc;
import io.ontomato.dataengine.service.sys.PostSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeCatalog;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.impl.ParameterizedRowPermissionSvc;
import io.ontomato.dataengine.service.sys.impl.PostSvcImpl;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.aop.framework.ProxyFactory;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.AnnotationTransactionAttributeSource;
import org.springframework.transaction.interceptor.TransactionInterceptor;
import org.springframework.transaction.support.SimpleTransactionStatus;
import org.springframework.web.server.ResponseStatusException;

class PermissionPolicyGovernancePanelSvcTest {
    private static final String DOMAIN = "d1";
    private static final String POST = "p1";
    private static final String CLASS = "Sales/Order~UK";
    private static final String CLASS_PATH = "/dataPermissions/Sales~1Order~0UK";
    private static final GovernancePanelCopy COPY = GovernancePanelCopy.of("zh-CN");

    private final PostSvc posts = mock(PostSvc.class);
    private final PostPermissionSvc grants = mock(PostPermissionSvc.class);
    private final ApplicationCatalog applications = mock(ApplicationCatalog.class);
    private final AdminService admin = mock(AdminService.class);
    private final UserSvc users = mock(UserSvc.class);
    private final SysPostDao postDao = mock(SysPostDao.class);
    private final SysRoleDao roleDao = mock(SysRoleDao.class);
    private final SysRolePostRltDao roles = mock(SysRolePostRltDao.class);
    private final SysDataPermissionDao dataDao = mock(SysDataPermissionDao.class);
    private final WorkflowStepGrantDao workflowStepGrantDao = mock(WorkflowStepGrantDao.class);
    private final ActionDao actionDao = mock(ActionDao.class);
    private final MetricViewDao metricViewDao = mock(MetricViewDao.class);
    private final FunctionDao functionDao = mock(FunctionDao.class);
    private final WorkflowDao workflowDao = mock(WorkflowDao.class);
    private final PlatformTasks platformTasks = mock(PlatformTasks.class);
    private final AuthorizationSubjects subjects = mock(AuthorizationSubjects.class);
    private final DomainMemberPolicy domainMemberPolicy = mock(DomainMemberPolicy.class);
    private final ObjectPermissionService objectPermissionService = mock(ObjectPermissionService.class);
    private final LangService langService = mock(LangService.class);
    private final OntologyAgentLabels ontologyAgentLabels = new OntologyAgentLabels(langService);

    private final InMemoryAuthorizationStore store = new InMemoryAuthorizationStore();
    private final ManagementOperations managementOperations = new ManagementOperations(List.of(
            () -> List.of(
                    new ManagementOperations.Operation(AuthorizationPolicies.READ, "查看授权策略", ManagementOperations.Access.READ),
                    new ManagementOperations.Operation(AuthorizationPolicies.CHANGE, "变更授权策略", ManagementOperations.Access.CHANGE),
                    new ManagementOperations.Operation("mcp.services.list", "查看 MCP 服务", ManagementOperations.Access.READ),
                    new ManagementOperations.Operation("platform.users.manage", "管理用户", ManagementOperations.Access.CHANGE))));
    private final AuthorizationService authorizationService = new AuthorizationService(
            subjects, store, managementOperations, mock(MemberCapabilityGrantLookup.class), mock(UserPermissionSvc.class));
    private final AuthorizationPolicies authorizationPolicies = new AuthorizationPolicies(
            store, managementOperations, authorizationService, actionDao, admin, null, null, null);
    private final PermissionPolicyObjectForm objectForm = new PermissionPolicyObjectForm(
            applications, actionDao, metricViewDao, functionDao, workflowDao, platformTasks, admin, ontologyAgentLabels);
    private final PermissionPolicyDataForm dataForm = new PermissionPolicyDataForm(grants, admin, users);
    private final PermissionPolicyGovernancePanelSvc owner = ownerWithObjectForm(objectForm);

    private PermissionPolicyGovernancePanelSvc ownerWithObjectForm(PermissionPolicyObjectForm form) {
        return new PermissionPolicyGovernancePanelSvc(posts, dataForm, form,
                authorizationService, authorizationPolicies, store, domainMemberPolicy,
                postDao, roleDao, roles, dataDao, workflowStepGrantDao, actionDao,
                mock(MemberPermissionPolicyDirectory.class), objectPermissionService);
    }

    private final UserDetail actor = new UserDetail();
    private final SysPost post = new SysPost();

    @BeforeEach
    void setUp() {
        actor.setId("admin");
        actor.setDomainId(DOMAIN);
        when(subjects.resolveRoles(DOMAIN, "admin")).thenReturn(
                new RoleResolution(Set.of("admin-role"), Set.of("admin-role"), List.of(), Set.of(), Map.of(), true));

        post.setId(POST);
        post.setPostName("Policy");
        post.setDomainId(DOMAIN);
        post.setParentId("legacy-parent");
        post.setSort(42);
        when(postDao.getById(POST)).thenReturn(post);
        when(postDao.queryList(any())).thenReturn(List.of(post));
        when(posts.saveOrUpdate(any())).thenReturn(POST);
        when(posts.saveOrUpdate(any(), any())).thenReturn(POST);
        when(langService.get("zh-CN", "OntologyAgent.retrieval.name")).thenReturn("取数员");
        when(langService.get("zh-CN", "OntologyAgent.retrieval.description")).thenReturn("基于当前本体回答完整的数据问题");
        when(langService.get("en", "OntologyAgent.retrieval.name")).thenReturn("Data retrieval");
        when(langService.get("en", "OntologyAgent.retrieval.description")).thenReturn("Answer a data question using the ontology");
        when(posts.isKnownPolicyType(any())).thenCallRealMethod();
        when(domainMemberPolicy.isReservedPolicy(DOMAIN, POST)).thenReturn(false);
        when(domainMemberPolicy.require(DOMAIN)).thenThrow(new IllegalStateException("none"));
    }

    @Test
    void editingPolicyFormsUseTheVerifiedReadersGrantWithoutResolvingRolesAgain() {
        String readPolicy = "reader-policy";
        store.grantManagementGroup(DOMAIN, readPolicy, "authorization", ManagementOperations.Access.READ);
        var reader = new SubjectContext(new VerifiedIdentity(DOMAIN, "reader", CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false),
                Map.of(), Set.of(), Set.of(readPolicy));

        post.setPostType(PolicyTypes.MANAGEMENT);
        store.grantManagementGroup(DOMAIN, POST, "authorization", ManagementOperations.Access.CHANGE);
        var management = owner.form(reader, POST, null, null, COPY);
        assertEquals(JSONObject.of("authorization", "CHANGE"),
                management.getJSONObject("values").getJSONObject("managementGroups"));

        post.setPostType(PolicyTypes.OBJECT);
        setupDataCatalog();
        var catalog = new JSONObject(Map.of("panels", List.of(Map.of("id", "panel-1", "label", "Catalog panel"))));
        var draft = JSONObject.of("panelGrants", Map.of("panel-1", "use"));
        var form = owner.form(reader, POST, draft, catalog, COPY);
        var matrix = fieldByPath(form.getJSONArray("fields"), "/panelGrants").getJSONObject("control");
        assertEquals("Catalog panel", matrix.getJSONArray("rows").getJSONObject(0).getString("label"));
        assertEquals("use", form.getJSONObject("values").getJSONObject("panelGrants").getString("panel-1"));
        verify(subjects, never()).resolveRoles(any(), any());
    }

    @Test
    void readsEntryOnlyPolicyOnPanelWorkerWithoutAServletRequest() {
        post.setPostType(PolicyTypes.OBJECT);
        // Policy 587724707850022 on 128 has only these four ENTRY/ENTER grants.
        var entryIds = List.of("settings/data-adapters", "settings/general-settings",
                "settings/model-connections", "settings/model-usage");
        store.objectGrants.put(POST, new LinkedHashSet<>(entryIds.stream()
                .map(id -> new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.ENTRY, id), Verb.ENTER, null))
                .toList()));
        store.grantManagementGroup(DOMAIN, POST, "authorization", ManagementOperations.Access.READ);
        var reader = new SubjectContext(new VerifiedIdentity(DOMAIN, "admin", CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false),
                Map.of(), Set.of(), Set.of(POST));
        var taskStore = mock(TaskStore.class);
        var definitions = mock(CapabilityDefinitions.class);
        var task = mock(Trigger.class);
        when(task.id()).thenReturn("nightly-sync");
        when(task.definition()).thenReturn(new TaskDefinition(
                "Nightly Sync", null, null, null, null, "UTC", null, null, "action", "posting"));
        when(taskStore.candidates(DOMAIN, null, null, null)).thenReturn(List.of(task));
        when(definitions.canRead(eq(reader), any())).thenReturn(true);
        var realTasks = new PlatformTasks(taskStore, new SaTokenIdentityService(null, null), null,
                null, null, null, definitions, null);
        var formOwner = ownerWithObjectForm(new PermissionPolicyObjectForm(
                applications, actionDao, metricViewDao, functionDao, workflowDao, realTasks, admin, ontologyAgentLabels));

        JSONObject form = formOwner.form(reader, POST, null, null, COPY);

        assertEquals(Set.copyOf(entryIds), Set.copyOf(form.getJSONObject("values").getList("entryIds", String.class)));
        assertEquals(0, form.getJSONObject("values").getIntValue("usageRoleCount"));
        var triggerRows = fieldByPath(form.getJSONArray("fields"), "/triggerGrants")
                .getJSONObject("control").getJSONArray("rows");
        assertEquals("nightly-sync", triggerRows.getJSONObject(0).getString("key"));
        var candidates = formOwner.objectGrantCandidates(reader, POST, "triggerGrants", null, null, null, COPY);
        assertEquals("nightly-sync", candidates.getJSONArray("options").getJSONObject(0).getString("value"));
    }

    @Test
    void describesCreateAndBothEditVariantsAndSerializesTheOwnerContract() {
        JSONObject create = owner.form(actor, null, JSONObject.of("postName", "Draft", "postType", 2,
                "dataPermissions", JSONObject.of("Ignored", new JSONObject())), COPY);
        // The page carries no parent policy and no sort value any more.
        assertEquals(Set.of("postName", "postDesc", "postType"), create.getJSONObject("values").keySet());
        assertEquals(List.of("/postName", "/postType", "/postDesc"), paths(create.getJSONArray("fields")));
        assertFalse(create.getJSONArray("fields").getJSONObject(1).getBooleanValue("readOnly"));
        assertEquals(3, control(create.getJSONArray("fields"), 2).getIntValue("rows"));
        assertFalse(create.getJSONArray("fields").getJSONObject(2).getBooleanValue("required"));
        verifyNoInteractions(applications, grants, admin, users);

        post.setPostType(1);
        store.grantManagementGroup(DOMAIN, POST, "authorization", ManagementOperations.Access.READ);
        JSONObject interfaceForm = owner.form(actor, POST,
                JSONObject.of("postName", "Draft", "managementGroups", JSONObject.of("authorization", "READ")), COPY);
        assertEquals(List.of("/postName", "/postType", "/postDesc", "/managementGroups"),
                paths(interfaceForm.getJSONArray("fields")));
        assertTrue(interfaceForm.getJSONArray("fields").getJSONObject(1).getBooleanValue("readOnly"));

        JSONObject groupsField = interfaceForm.getJSONArray("fields").getJSONObject(3);
        assertEquals("共 3 个功能组、4 项操作", groupsField.getString("help"));
        assertControlsMatchFormContract(interfaceForm.getJSONArray("fields"));
        JSONObject groupsControl = groupsField.getJSONObject("control");
        assertEquals("choice-matrix", groupsControl.getString("kind"));
        assertEquals("table", groupsControl.getString("presentation"));
        assertEquals(3, groupsControl.getJSONArray("rows").size());

        post.setPostType(PolicyTypes.OBJECT);
        setupDataCatalog();
        JSONObject objects = owner.form(actor, POST, null, COPY);
        assertEquals(List.of(
                "/postName", "/postType", "/postDesc",
                "/entryIds", "/panelGrants", "/projectionGrants", "/componentGrants", "/agentGrants",
                "/metricGrants", "/readFunctionGrants", "/triggerGrants",
                "/actionGrants", "/actionEditGrants", "/workflowGrants", "/writeFunctionGrants",
                "/applicationGrants", "/createKinds"),
                paths(objects.getJSONArray("fields")));
        // Two tabs (entry + unified object), and every grantable kind naming the tab it sits in.
        JSONArray vocabulary = objects.getJSONObject("values").getJSONArray("grantVocabulary");
        assertEquals(List.of("entry", "object"), vocabulary.stream()
                .map(JSONObject.class::cast).map(item -> item.getString("key")).toList());
        Map<String, JSONObject> grantsByKind = new LinkedHashMap<>();
        for (Object tabItem : vocabulary) {
            for (Object kindItem : ((JSONObject) tabItem).getJSONArray("kinds")) {
                JSONObject kind = (JSONObject) kindItem;
                grantsByKind.put(kind.getString("kind"), kind);
            }
        }
        assertEquals(List.of("ENTER"), grantsByKind.get("ENTRY").getList("verbs", String.class));
        assertEquals("/entryIds", grantsByKind.get("ENTRY").getString("field"));
        assertEquals(List.of("CREATE", "EDIT", "USE"), grantsByKind.get("PANEL").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "EDIT", "USE", "VIEW"), grantsByKind.get("AGENT").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "EDIT", "USE"), grantsByKind.get("METRIC").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "EDIT", "USE"), grantsByKind.get("READ_FUNCTION").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "EDIT"), grantsByKind.get("APPLICATION").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "EDIT", "EXECUTE"), grantsByKind.get("ACTION").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "EDIT"), grantsByKind.get("WORKFLOW").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "EDIT"), grantsByKind.get("WRITE_FUNCTION").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "EDIT", "USE"), grantsByKind.get("TRIGGER").getList("verbs", String.class));
        // Skills are never granted on their own, so the vocabulary leaves them out.
        assertFalse(grantsByKind.containsKey("SKILL"));
        assertEquals(PermissionPolicyGrantVocabulary.Tab.ENTRY.key(),
                fieldByPath(objects.getJSONArray("fields"), "/entryIds").getString("section"));
        assertFalse(fieldByPath(objects.getJSONArray("fields"), "/entryIds").getBooleanValue("readOnly"));
        assertEquals(PermissionPolicyGrantVocabulary.Tab.OBJECT.key(),
                fieldByPath(objects.getJSONArray("fields"), "/agentGrants").getString("section"));
        assertEquals(PermissionPolicyGrantVocabulary.Tab.OBJECT.key(),
                fieldByPath(objects.getJSONArray("fields"), "/workflowGrants").getString("section"));
        JSONObject actionGrantsField = fieldByPath(objects.getJSONArray("fields"), "/actionGrants");
        assertEquals("object-array", actionGrantsField.getJSONObject("control").getString("kind"));
        assertEquals(List.of("/actionId", "/scopeKind", "/className", "/field"),
                paths(actionGrantsField.getJSONObject("control").getJSONArray("itemFields")));
        assertControlsMatchFormContract(objects.getJSONArray("fields"));

        post.setPostType(PolicyTypes.BUSINESS_DATA);
        setupDataCatalog();
        JSONObject data = owner.form(actor, POST, null, COPY);
        assertEquals(List.of("/postName", "/postType", "/postDesc", "/dataPermissions"),
                paths(data.getJSONArray("fields")));
        assertControlsMatchFormContract(data.getJSONArray("fields"));
        JSONObject dataPermissionsField = fieldByPath(data.getJSONArray("fields"), "/dataPermissions");
        JSONArray classFields = dataPermissionsField.getJSONObject("control").getJSONArray("fields");
        assertEquals(List.of("/Sales~1Order~0UK", "/Customer"), paths(classFields));
        JSONArray children = control(classFields, 0).getJSONArray("fields");
        JSONObject matrix = control(children, 0);
        assertEquals("choice-matrix", matrix.getString("kind"));
        assertEquals(List.of(0, 1, 2), matrix.getJSONArray("options").stream()
                .map(JSONObject.class::cast).map(option -> option.getIntValue("value")).toList());
        assertTrue(matrix.getJSONArray("options").stream()
                .map(JSONObject.class::cast).noneMatch(option -> option.containsKey("visible")));
        assertTrue(matrix.getJSONArray("rows").getJSONObject(0).getBooleanValue("disabled"));
        assertEquals("主键随类可见。", matrix.getJSONArray("rows").getJSONObject(0).getString("disabledReason"));
        assertEquals("amount.total", matrix.getJSONArray("rows").getJSONObject(2).getString("key"));
        JSONObject row = control(children, 1);
        JSONArray groups = row.getJSONArray("variables");
        assertEquals(10, row.getIntValue("rows"));
        assertEquals(4, groups.size());
        assertEquals("账号字段", groups.getJSONObject(0).getString("label"));
        assertEquals("{{account.userName}}", groups.getJSONObject(0).getJSONArray("items").getJSONObject(0).getString("value"));
        assertEquals("自定义属性", groups.getJSONObject(1).getString("label"));
        assertTrue(groups.getJSONObject(1).getJSONArray("items").isEmpty());
        assertFalse(groups.getJSONObject(1).getString("emptyHint").isBlank());
        assertEquals("组织字段", groups.getJSONObject(2).getString("label"));
        assertEquals("{{org.self}}", groups.getJSONObject(2).getJSONArray("items").getJSONObject(0).getString("value"));
        assertEquals("decimal", groups.getJSONObject(3).getJSONArray("items").getJSONObject(1).getString("badge"));
        assertTrue(data.getJSONObject("values").getJSONObject("dataPermissions").isEmpty());
        assertTrue(data.getJSONObject("values").getJSONArray("dataClassSummaries").isEmpty());
    }

    @Test
    void readsPolicyUsageFromTheAuthorizationStoreWithoutTheLegacyRolePostFallback() {
        store.setPolicies("role-1", List.of(new PolicyRef("role-1", POST, PolicyKind.MANAGEMENT)));
        SysRole role = new SysRole();
        role.setId("role-1");
        role.setRoleName("Operators");
        role.setDomainId(DOMAIN);
        when(roleDao.getByIds(Set.of("role-1"))).thenReturn(List.of(role));
        when(objectPermissionService.countPolicyAffectedUsers(DOMAIN, Set.of("role-1"))).thenReturn(1);

        JSONObject usage = owner.usage(actor, POST, COPY);

        assertEquals(1, usage.getIntValue("roleCount"));
        assertEquals(1, usage.getIntValue("userCount"));
        assertEquals(JSONObject.of("id", "role-1", "name", "Operators"), usage.getJSONArray("roles").getJSONObject(0));
        assertEquals("智能体", usage.getJSONObject("kindLabels").getString("AGENT"));
        assertEquals("面板", usage.getJSONObject("kindLabels").getString("PANEL"));
        assertEquals("动作", usage.getJSONObject("kindLabels").getString("ACTION"));
        assertEquals("使用", usage.getJSONObject("verbLabels").getString("USE"));
        assertEquals("编辑", usage.getJSONObject("verbLabels").getString("EDIT"));
        assertEquals("执行", usage.getJSONObject("verbLabels").getString("EXECUTE"));
        verify(roles, never()).queryList(any());
    }

    @Test
    void marksDeletedGrantedObjectsAndUsesDeclaredEntryLabels() {
        post.setPostType(PolicyTypes.OBJECT);
        String missingAgentId = "0b3a58e3-e523-40d2-982d-8f8d8ed5f869";
        String liveAgentId = "a4565732-17b2-4a9a-86f8-38aed8c42d2b";
        store.objectGrants.put(POST, new LinkedHashSet<>(List.of(
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, liveAgentId), Verb.USE, null),
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, missingAgentId), Verb.USE, null))));
        when(applications.entriesInDomain(DOMAIN)).thenCallRealMethod();
        when(applications.all()).thenReturn(List.of(
                JSONObject.of("id", "home",
                        "names", JSONObject.of("en", "Personal workspace", "zh-CN", "个人工作台"),
                        "entry", JSONObject.of("path", "/home", "renderer", "panels"),
                        "panelUses", List.of(new ApplicationPanelUse("home-object-detail-body", "home-object-detail-body",
                                "builtin-product-object-detail-body", "/home/object-detail", null, Map.of("zh-CN", "对象详情内容")))),
                JSONObject.of("id", "custom-app", "domainId", DOMAIN,
                        "names", JSONObject.of("en", "Custom App", "zh-CN", "定制应用"),
                        "entry", JSONObject.of("path", "/applications/custom-app", "renderer", "panels"),
                        "panelUses", List.of(new ApplicationPanelUse("custom-detail-use", "custom-detail-use",
                                "panel-custom-detail", "/applications/custom-app/detail", null, Map.of("zh-CN", "定制详情入口"))))));

        JSONObject workbenchCatalog = JSONObject.of(
                "agents", JSONArray.of(JSONObject.of("id", liveAgentId, "label", "办事助手")),
                "panels", JSONArray.of(JSONObject.of("id", "panel-custom-detail", "label", "定制详情面板")));

        JSONObject form = owner.form(actor, POST, null, workbenchCatalog, COPY);

        // Localized kind vocabulary in zh-CN: Agent -> 智能体, Action -> 动作
        JSONArray vocabulary = form.getJSONObject("values").getJSONArray("grantVocabulary");
        JSONObject productTab = vocabulary.getJSONObject(1);
        JSONObject agentKind = productTab.getJSONArray("kinds").stream()
                .map(JSONObject.class::cast)
                .filter(item -> "AGENT".equals(item.getString("kind")))
                .findFirst().orElseThrow();
        assertEquals("智能体", agentKind.getString("label"));

        // Deleted agent row keeps its real ID, carries missing badge and readable description
        JSONObject agentField = form.getJSONArray("fields").stream()
                .map(JSONObject.class::cast)
                .filter(f -> "/agentGrants".equals(f.getString("path")))
                .findFirst().orElseThrow();
        JSONObject missingRow = agentField.getJSONObject("control").getJSONArray("rows").stream()
                .map(JSONObject.class::cast)
                .filter(r -> missingAgentId.equals(r.getString("key")))
                .findFirst().orElseThrow();
        assertEquals(missingAgentId, missingRow.getString("label"));
        assertEquals("已不存在", missingRow.getString("badge"));
        assertTrue(missingRow.getString("description").contains("智能体"));
        assertTrue(missingRow.getString("description").contains(missingAgentId));

        // Both built-in and custom entries use their declared names.
        JSONObject entryField = form.getJSONArray("fields").stream()
                .map(JSONObject.class::cast)
                .filter(f -> "/entryIds".equals(f.getString("path")))
                .findFirst().orElseThrow();
        JSONArray entryOpts = entryField.getJSONObject("control").getJSONArray("options");
        JSONObject homeDetailOpt = entryOpts.stream()
                .map(JSONObject.class::cast)
                .filter(o -> "home/home-object-detail-body".equals(o.getString("value")))
                .findFirst().orElseThrow();
        assertEquals("对象详情内容", homeDetailOpt.getString("label"));
        assertEquals("home/home-object-detail-body", homeDetailOpt.getString("description"));
        JSONObject customDetailOpt = entryOpts.stream()
                .map(JSONObject.class::cast)
                .filter(o -> "custom-app/custom-detail-use".equals(o.getString("value")))
                .findFirst().orElseThrow();
        assertEquals("定制详情入口", customDetailOpt.getString("label"));
    }

    @Test
    void policyObjectFormExcludesDetailEntriesFromOptionsValuesAndRejectsDetailGrantSubmission() {
        post.setPostType(PolicyTypes.OBJECT);
        var list = new ApplicationPanelUse("custom-list-use", "custom-list-use",
                "panel-custom-list", "/applications/custom-app/list", null, Map.of("zh-CN", "定制列表入口"));
        var detail = new ApplicationPanelUse("custom-detail-use", "custom-detail-use",
                "panel-custom-detail", "/applications/custom-app/detail", null, Map.of("zh-CN", "定制详情入口"),
                null, null, null, null, null, null, false, "custom-list-use");
        when(applications.entriesInDomain(DOMAIN)).thenCallRealMethod();
        when(applications.detailEntryIds(DOMAIN)).thenCallRealMethod();
        when(applications.all()).thenReturn(List.of(
                JSONObject.of("id", "custom-app", "domainId", DOMAIN,
                        "names", JSONObject.of("en", "Custom App", "zh-CN", "定制应用"),
                        "entry", JSONObject.of("path", "/applications/custom-app", "renderer", "panels"),
                        "panelUses", List.of(list, detail))));
        store.objectGrants.put(POST, new LinkedHashSet<>(List.of(
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.ENTRY, "custom-app/custom-list-use"), Verb.ENTER, null),
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.ENTRY, "custom-app/custom-detail-use"), Verb.ENTER, null))));

        JSONObject form = owner.form(actor, POST, null, JSONObject.of(), COPY);
        JSONArray entryOpts = fieldByPath(form.getJSONArray("fields"), "/entryIds")
                .getJSONObject("control").getJSONArray("options");
        var optionValues = entryOpts.stream().map(JSONObject.class::cast).map(o -> o.getString("value")).toList();
        assertTrue(optionValues.contains("custom-app/custom-list-use"));
        assertFalse(optionValues.contains("custom-app/custom-detail-use"));
        assertEquals(List.of("custom-app/custom-list-use"), form.getJSONObject("values").getList("entryIds", String.class));

        var error = assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor, JSONObject.of(
                "id", POST,
                "entryIds", List.of("custom-app/custom-list-use", "custom-app/custom-detail-use"),
                "submittedFields", List.of("/entryIds")), COPY));
        assertTrue(error.getMessage().contains("custom-app/custom-detail-use"));
    }

    @Test
    void includesOntologyRetrieverInAgentRowsCandidatesSaveAndObjectNameWhileKeepingDeletedAgentsMarkedMissing() {
        post.setPostType(PolicyTypes.OBJECT);
        String missingAgentId = "0b3a58e3-e523-40d2-982d-8f8d8ed5f869";
        String liveAgentId = "a4565732-17b2-4a9a-86f8-38aed8c42d2b";
        store.objectGrants.put(POST, new LinkedHashSet<>(List.of(
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, OntologyAgentStore.RETRIEVER), Verb.USE, null),
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, missingAgentId), Verb.USE, null))));
        JSONObject workbenchCatalog = JSONObject.of(
                "agents", JSONArray.of(JSONObject.of("id", liveAgentId, "label", "智能助手")));

        JSONObject zhForm = owner.form(actor, POST, null, workbenchCatalog, COPY);
        JSONArray zhRows = fieldByPath(zhForm.getJSONArray("fields"), "/agentGrants")
                .getJSONObject("control").getJSONArray("rows");
        JSONObject retrieverRow = zhRows.stream().map(JSONObject.class::cast)
                .filter(row -> OntologyAgentStore.RETRIEVER.equals(row.getString("key")))
                .findFirst().orElseThrow();
        assertEquals("取数员", retrieverRow.getString("label"));
        assertFalse(retrieverRow.containsKey("badge"));
        assertEquals("基于当前本体回答完整的数据问题", retrieverRow.getString("description"));
        assertEquals("use", zhForm.getJSONObject("values").getJSONObject("agentGrants").getString(OntologyAgentStore.RETRIEVER));

        // Genuinely deleted agent still carries the missing badge and cleanup description
        JSONObject missingRow = zhRows.stream().map(JSONObject.class::cast)
                .filter(row -> missingAgentId.equals(row.getString("key")))
                .findFirst().orElseThrow();
        assertEquals(missingAgentId, missingRow.getString("label"));
        assertEquals("已不存在", missingRow.getString("badge"));

        // English locale switches retriever name consistently
        GovernancePanelCopy enCopy = GovernancePanelCopy.of("en");
        JSONObject enForm = owner.form(actor, POST, null, workbenchCatalog, enCopy);
        JSONObject enRetrieverRow = fieldByPath(enForm.getJSONArray("fields"), "/agentGrants")
                .getJSONObject("control").getJSONArray("rows").stream().map(JSONObject.class::cast)
                .filter(row -> OntologyAgentStore.RETRIEVER.equals(row.getString("key")))
                .findFirst().orElseThrow();
        assertEquals("Data retrieval", enRetrieverRow.getString("label"));

        // Effective access name lookup resolves retriever instead of marking it missing
        var reader = new SubjectContext(new VerifiedIdentity(DOMAIN, "admin", CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), true),
                Map.of(), Set.of(), Set.of());
        assertEquals("取数员", objectForm.objectName(reader, Kind.AGENT, OntologyAgentStore.RETRIEVER, workbenchCatalog, COPY));
        assertEquals("Data retrieval", objectForm.objectName(reader, Kind.AGENT, OntologyAgentStore.RETRIEVER, workbenchCatalog, enCopy));

        // When retriever is not granted in saved grants or draft, it appears in the Add Object -> Agent picker
        store.objectGrants.put(POST, new LinkedHashSet<>());
        JSONObject candidates = owner.objectGrantCandidates(actor, POST, "agentGrants", null, "取数员", workbenchCatalog, COPY);
        assertEquals(1, candidates.getIntValue("total"));
        JSONObject retrieverOption = candidates.getJSONArray("options").getJSONObject(0);
        assertEquals(OntologyAgentStore.RETRIEVER, retrieverOption.getString("value"));
        assertEquals("取数员", retrieverOption.getString("label"));

        // Adding and saving retriever persists Verb.USE and reloads without missing badge
        owner.save(actor, JSONObject.of(
                "id", POST,
                "agentGrants", JSONObject.of(OntologyAgentStore.RETRIEVER, "use"),
                "submittedFields", List.of("/agentGrants")), COPY);
        assertTrue(store.policyObjectGrants(DOMAIN, POST).contains(
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, OntologyAgentStore.RETRIEVER), Verb.USE, null)));
        JSONObject afterSaveCandidates = owner.objectGrantCandidates(actor, POST, "agentGrants", null, "取数员", workbenchCatalog, COPY);
        assertEquals(0, afterSaveCandidates.getIntValue("total"));
    }

    @Test
    void objectGrantCandidatesUseTheVerifiedSubjectAndKeepTheHttpDraftAndSearchRules() {
        post.setPostType(PolicyTypes.OBJECT);
        String readPolicy = "reader-policy";
        store.grantManagementGroup(DOMAIN, readPolicy, "authorization", ManagementOperations.Access.READ);
        var reader = new SubjectContext(new VerifiedIdentity(DOMAIN, "reader", CredentialLimit.UNRESTRICTED),
                new RoleResolution(Set.of(), Set.of(), List.of(), Set.of(), Map.of(), false),
                Map.of(), Set.of(), Set.of(readPolicy));
        var catalog = JSONObject.of("panels", JSONArray.of(
                JSONObject.of("id", "p-granted", "label", "North assigned"),
                JSONObject.of("id", "p-new", "label", "North available"),
                JSONObject.of("id", "p-south", "label", "South available")));
        var draft = JSONObject.of("panelGrants", JSONObject.of("p-granted", "use"));

        var candidates = owner.objectGrantCandidates(reader, POST, "panelGrants", draft, " NORTH ", catalog, COPY);
        assertEquals(JSONObject.of("options", JSONArray.of(
                JSONObject.of("primaryKey", "p-new", "value", "p-new", "label", "North available")),
                "total", 1), candidates);
        verify(subjects, never()).resolveRoles(any(), any());
        assertEquals(candidates, owner.objectGrantCandidates(actor, POST, "panelGrants", draft, " NORTH ", catalog, COPY));
    }

    @Test
    void objectGrantCandidatesReturnOnlyPanelOptionKeysAcrossFields() {
        post.setPostType(PolicyTypes.OBJECT);
        setupObjectAndDataCatalogs();

        Set<String> allowedOptionKeys = Set.of("primaryKey", "value", "label", "description");
        JSONObject workbenchCatalog = JSONObject.of(
                "panels", JSONArray.of(
                        JSONObject.of("id", "panel-granted", "label", "Granted Panel"),
                        JSONObject.of("id", "panel-open", "label", "Open Panel", "description", "Overview")),
                "projections", JSONArray.of(),
                "components", JSONArray.of(),
                "agents", JSONArray.of(JSONObject.of("id", "agent-1", "label", "Analyst Agent", "description", "SQL helper")));

        Map<String, Object> rawDraft = new LinkedHashMap<>();
        rawDraft.put("panelGrants", Map.of("panel-granted", "use"));
        rawDraft.put("projectionGrants", Map.of());
        rawDraft.put("metricGrants", Map.of());
        rawDraft.put("grantVocabulary", Map.of("tabs", List.of()));
        JSONObject draft = new JSONObject(rawDraft);

        for (String field : List.of("all", "panelGrants", "agentGrants")) {
            JSONObject reply = owner.objectGrantCandidates(actor, POST, field, draft, null, workbenchCatalog, COPY);
            assertEquals(Set.of("options", "total"), reply.keySet());
            JSONArray options = reply.getJSONArray("options");
            assertNotNull(options);
            assertEquals(options.size(), reply.getIntValue("total"));
            assertTrue(options.size() > 0, "Expected at least one candidate for field=" + field);
            for (int i = 0; i < options.size(); i++) {
                JSONObject option = options.getJSONObject(i);
                assertTrue(allowedOptionKeys.containsAll(option.keySet()),
                        "Unexpected option keys for field=" + field + ": " + option.keySet());
                assertNotNull(option.getString("primaryKey"));
                assertFalse(option.getString("primaryKey").isBlank());
                assertTrue(option.containsKey("value"));
                assertNotNull(option.getString("label"));
                assertFalse(option.getString("label").isBlank());
            }
        }

        // In "all" mode, kindLabel is surfaced inside the description field.
        JSONArray allOptions = owner.objectGrantCandidates(actor, POST, "all", draft, null, workbenchCatalog, COPY)
                .getJSONArray("options");
        JSONObject panelOption = allOptions.stream().map(JSONObject.class::cast)
                .filter(opt -> "panel-open".equals(opt.getString("primaryKey"))).findFirst().orElseThrow();
        assertEquals(COPY.get("policy.kind.panel") + " · Overview", panelOption.getString("description"));
    }

    @Test
    void rejectsObjectGrantCandidatesForPoliciesThatAreNotEntryAndObjectPolicies() {
        post.setPostType(1);

        GovernancePanelRefusal refusal = assertThrows(GovernancePanelRefusal.class, () -> owner.objectGrantCandidates(
                actor, POST, "panelGrants", new JSONObject(), null, new JSONObject(), COPY));

        assertEquals("POLICY_NOT_OBJECT_TYPE", refusal.code());
    }

    @Test
    void describesSavedVisibleFieldCountsForConfiguredDataClasses() {
        post.setPostType(PolicyTypes.BUSINESS_DATA);
        setupDataCatalog();
        when(grants.getAllDataPermissionByPostId(POST, DOMAIN)).thenReturn(List.of(
                dataRule("matrix", 2, "{\"id\":1,\"amount\":2,\"amount.total\":9}")));

        JSONObject form = owner.form(actor, POST, null, COPY);
        JSONArray summaries = form.getJSONObject("values").getJSONArray("dataClassSummaries");
        assertEquals(1, summaries.size());
        assertEquals(CLASS, summaries.getJSONObject(0).getString("className"));
        assertEquals(2, summaries.getJSONObject(0).getIntValue("visibleFieldCount"));

        JSONObject draft = JSONObject.of("dataPermissions", JSONObject.of(CLASS,
                JSONObject.of("fieldPermissions", JSONObject.of("id", 1, "amount", 0, "amount.total", 0),
                        "rowPermission", "draft condition")));
        JSONArray draftSummaries = owner.form(actor, POST, draft, COPY).getJSONObject("values")
                .getJSONArray("dataClassSummaries");
        assertEquals(2, draftSummaries.getJSONObject(0).getIntValue("visibleFieldCount"));
    }

    @Test
    void triggerPolicyAuthoringUsesUseEditLadderAndRejectsStandaloneView() {
        var errors = new ArrayList<com.fasterxml.jackson.databind.node.ObjectNode>();
        var grants = objectForm.mergeObjectGrantChanges(DOMAIN, POST, List.of(), JSONObject.of(
                "createKinds", List.of("TRIGGER"),
                "triggerGrants", JSONObject.of("editor-only", "edit", "operator", "use")), errors, COPY);
        assertTrue(errors.isEmpty());
        assertEquals(Set.of("editor-only:EDIT", "operator:USE", ":CREATE"), grants.stream()
                .filter(grant -> grant.target().kind() == Kind.TRIGGER)
                .map(grant -> grant.target().id() + ":" + grant.verb())
                .collect(java.util.stream.Collectors.toSet()));

        var viewErrors = new ArrayList<com.fasterxml.jackson.databind.node.ObjectNode>();
        objectForm.mergeObjectGrantChanges(DOMAIN, POST, List.of(), JSONObject.of(
                "triggerGrants", JSONObject.of("viewer-only", "view")), viewErrors, COPY);
        assertFalse(viewErrors.isEmpty());
    }

    @Test
    void keepsTheStoredParentAndSortWhenThePageNoLongerCarriesThem() {
        post.setPostType(1);
        post.setParentId("p0");
        post.setSort(5);
        SysPost root = policy("p0", "Root", "0", 1);
        SysPost child = policy("p2", "Child", POST, 2);
        when(postDao.queryList(any())).thenReturn(List.of(root, post, child));

        JSONObject form = owner.form(actor, POST, null, COPY);
        assertFalse(form.getJSONObject("values").containsKey("parentId"));
        assertFalse(form.getJSONObject("values").containsKey("sort"));
        assertTrue(paths(form.getJSONArray("fields")).stream().noneMatch(path -> path.equals("/parentId") || path.equals("/sort")));

        // Renaming keeps the branch and the order the row already had.
        owner.save(actor, JSONObject.of("id", POST, "postName", "Renamed",
                "submittedFields", List.of("/postName")), COPY);
        ArgumentCaptor<SysPost> renamed = ArgumentCaptor.forClass(SysPost.class);
        verify(posts).saveOrUpdate(renamed.capture(), eq("zh-CN"));
        assertEquals("p0", renamed.getValue().getParentId());
        assertEquals(5, renamed.getValue().getSort());

        // A page that still submits them is refused, not silently obeyed.
        assertEquals("/parentId", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "parentId", "p2", "submittedFields", List.of("/parentId")), COPY))));
        assertEquals("/sort", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "sort", 15, "submittedFields", List.of("/sort")), COPY))));

        // A new policy starts at the root with order 0.
        owner.save(actor, JSONObject.of("postName", "Brand New", "postType", 1), COPY);
        ArgumentCaptor<SysPost> created = ArgumentCaptor.forClass(SysPost.class);
        verify(posts, org.mockito.Mockito.times(2)).saveOrUpdate(created.capture(), eq("zh-CN"));
        assertEquals("0", created.getValue().getParentId());
        assertEquals(0, created.getValue().getSort());
    }

    @Test
    void delegatesPolicyNameUniquenessSolelyToPostSvcAndAllowsSameNameAcrossTypes() {
        SysPost existingObject = policy("p-obj", "对象权限", "0", 1);
        existingObject.setPostType(PolicyTypes.OBJECT);
        SysPostDao dao = mock(SysPostDao.class);
        when(dao.queryList(any())).thenAnswer(invocation -> {
            CSysPost query = invocation.getArgument(0);
            if (query != null
                    && DOMAIN.equals(query.getDomainIdEqual())
                    && Objects.equals(existingObject.getPostType(), query.getPostType())
                    && existingObject.getPostName().equals(query.getPostNameEqual())) {
                return List.of(existingObject);
            }
            return List.of();
        });
        when(dao.saveOrUpdate(any())).thenReturn("p-new");

        PostSvc realPostSvc = new PostSvcImpl(dao, grants, roles, domainMemberPolicy);
        PermissionPolicyGovernancePanelSvc panel = new PermissionPolicyGovernancePanelSvc(
                realPostSvc, dataForm, objectForm,
                authorizationService, authorizationPolicies, store, domainMemberPolicy,
                dao, roleDao, roles, dataDao, workflowStepGrantDao, actionDao,
                mock(MemberPermissionPolicyDirectory.class), objectPermissionService);

        // Panel draft read does not self-check name uniqueness.
        JSONObject createForm = panel.form(actor, null,
                JSONObject.of("postName", "对象权限", "postType", PolicyTypes.OBJECT), COPY);
        assertTrue(createForm.getJSONArray("errors").isEmpty());

        // Same name with the same type is refused by PostSvc on /postName.
        OwnerFieldRefusal refusal = assertThrows(OwnerFieldRefusal.class, () -> panel.save(actor,
                JSONObject.of("postName", "对象权限", "postType", PolicyTypes.OBJECT), COPY));
        assertEquals(PostSvc.POLICY_NAME_EXISTS, refusal.code());
        assertEquals("该类型下已有同名策略", refusal.getMessage());
        assertEquals(1, refusal.errors().size());
        assertEquals("/postName", refusal.errors().getFirst().get("field").asText());
        assertEquals("already_exists", refusal.errors().getFirst().get("code").asText());
        assertEquals("该类型下已有同名策略", refusal.errors().getFirst().get("message").asText());

        // Same name with a different type succeeds.
        JSONObject saved = panel.save(actor,
                JSONObject.of("postName", "对象权限", "postType", PolicyTypes.MANAGEMENT), COPY);
        assertEquals("p-new", saved.getString("id"));
    }

    @Test
    void readsAndSavesManagementGroupsWithActualLevelsAndExpandableOperations() {
        post.setPostType(1);
        store.grantManagementGroup(DOMAIN, POST, "mcp", ManagementOperations.Access.READ);

        JSONObject form = owner.form(actor, POST, null, COPY);
        JSONArray catalog = form.getJSONObject("values").getJSONArray("managementGroupCatalog");
        Map<String, JSONObject> byId = new LinkedHashMap<>();
        for (int i = 0; i < catalog.size(); i++) {
            JSONObject entry = catalog.getJSONObject(i);
            byId.put(entry.getString("groupId"), entry);
        }

        assertEquals("权限与策略管理", byId.get("authorization").getString("name"));
        assertEquals(List.of("READ", "CHANGE"), byId.get("authorization").getList("levels", String.class));
        assertEquals(2, byId.get("authorization").getIntValue("operationCount"));
        assertEquals("MCP 服务", byId.get("mcp").getString("name"));
        assertEquals(List.of("READ"), byId.get("mcp").getList("levels", String.class));
        assertEquals(1, byId.get("mcp").getIntValue("operationCount"));
        assertEquals("平台管理", byId.get("platform").getString("name"));
        assertEquals(List.of("CHANGE"), byId.get("platform").getList("levels", String.class));
        assertEquals(1, byId.get("platform").getIntValue("operationCount"));
        assertEquals(JSONObject.of("mcp", "READ"), form.getJSONObject("values").getJSONObject("managementGroups"));

        JSONObject savePayload = JSONObject.of(
                "id", POST,
                "postName", "Renamed Interface Policy",
                "managementGroups", JSONObject.of("authorization", "CHANGE"),
                "submittedFields", List.of("/postName", "/managementGroups"));
        assertEquals(POST, owner.save(actor, savePayload, COPY).getString("id"));

        assertEquals(Map.of("authorization", ManagementOperations.Access.CHANGE),
                store.managementGroups(DOMAIN, Set.of(POST)));

        // Leaf pointer submission updates only the touched group while keeping existing ones.
        JSONObject leafSave = JSONObject.of(
                "id", POST,
                "managementGroups", JSONObject.of("mcp", "READ"),
                "submittedFields", List.of("/managementGroups/mcp"));
        owner.save(actor, leafSave, COPY);
        assertEquals(Map.of(
                "authorization", ManagementOperations.Access.CHANGE,
                "mcp", ManagementOperations.Access.READ),
                store.managementGroups(DOMAIN, Set.of(POST)));

        JSONObject reloaded = owner.form(actor, POST, null, COPY);
        assertEquals(JSONObject.of("authorization", "CHANGE", "mcp", "READ"),
                reloaded.getJSONObject("values").getJSONObject("managementGroups"));
    }

    @Test
    void jdbcAuthorizationStorePersistsManagementGroupsInManagementPolicyGroupTable() {
        org.h2.jdbcx.JdbcDataSource dataSource = new org.h2.jdbcx.JdbcDataSource();
        dataSource.setURL("jdbc:h2:mem:mgmt-" + java.util.UUID.randomUUID()
                + ";MODE=PostgreSQL;DATABASE_TO_LOWER=TRUE;DB_CLOSE_DELAY=-1");
        JdbcTemplate jdbc = new JdbcTemplate(dataSource);
        jdbc.execute("""
                CREATE TABLE sys_post (
                    id VARCHAR(64) PRIMARY KEY,
                    domain_id VARCHAR(64) NOT NULL,
                    post_type INT NOT NULL
                )
                """);
        jdbc.execute("""
                CREATE TABLE management_policy_group (
                    domain_id VARCHAR(64) NOT NULL,
                    policy_id VARCHAR(64) NOT NULL,
                    group_id VARCHAR(128) NOT NULL,
                    access VARCHAR(16) NOT NULL CHECK (access IN ('READ', 'CHANGE')),
                    PRIMARY KEY (domain_id, policy_id, group_id)
                )
                """);
        jdbc.update("INSERT INTO sys_post (id, domain_id, post_type) VALUES (?, ?, ?)", POST, DOMAIN, 1);
        jdbc.update("INSERT INTO sys_post (id, domain_id, post_type) VALUES (?, ?, ?)", "p2", DOMAIN, 1);
        jdbc.update("INSERT INTO management_policy_group (domain_id, policy_id, group_id, access) VALUES (?, ?, 'authorization', 'READ')",
                DOMAIN, POST);
        jdbc.update("INSERT INTO management_policy_group (domain_id, policy_id, group_id, access) VALUES (?, ?, 'mcp', 'READ')",
                DOMAIN, POST);
        jdbc.update("INSERT INTO management_policy_group (domain_id, policy_id, group_id, access) VALUES (?, 'p2', 'authorization', 'CHANGE')",
                DOMAIN);

        JdbcAuthorizationStore jdbcStore = new JdbcAuthorizationStore(jdbc, mock(DomainMemberPolicy.class));
        assertEquals(Map.of(
                "authorization", ManagementOperations.Access.READ,
                "mcp", ManagementOperations.Access.READ),
                jdbcStore.managementGroups(DOMAIN, Set.of(POST)));
        assertEquals(Map.of(POST, 2L), jdbcStore.countManagementGroupsByPolicy(DOMAIN, Set.of(POST)));

        // Merging multiple policies keeps the highest level per group.
        assertEquals(Map.of(
                "authorization", ManagementOperations.Access.CHANGE,
                "mcp", ManagementOperations.Access.READ),
                jdbcStore.managementGroups(DOMAIN, Set.of(POST, "p2")));

        jdbcStore.revokeManagementGroup(DOMAIN, POST, "mcp");
        assertEquals(Map.of("authorization", ManagementOperations.Access.READ),
                jdbcStore.managementGroups(DOMAIN, Set.of(POST)));

        // Verify grantManagementGroup uses a single PostgreSQL ON CONFLICT DO UPDATE upsert.
        JdbcTemplate spyJdbc = org.mockito.Mockito.spy(jdbc);
        org.mockito.ArgumentCaptor<org.springframework.jdbc.core.PreparedStatementCreator> pscCaptor =
                org.mockito.ArgumentCaptor.forClass(org.springframework.jdbc.core.PreparedStatementCreator.class);
        org.mockito.Mockito.doReturn(1).when(spyJdbc).update(pscCaptor.capture());
        new JdbcAuthorizationStore(spyJdbc, mock(DomainMemberPolicy.class))
                .grantManagementGroup(DOMAIN, POST, "authorization", ManagementOperations.Access.CHANGE);
        String upsertSql = ((org.springframework.jdbc.core.SqlProvider) pscCaptor.getValue()).getSql();
        assertTrue(upsertSql.contains(
                "ON CONFLICT (domain_id, policy_id, group_id) DO UPDATE SET access = EXCLUDED.access"),
                upsertSql);
    }

    @Test
    void saveShowsOwnerPolicyTypeRefusalOnTheExistingField() {
        var refusal = assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("postName", "New policy", "postType", 99), COPY));

        assertEquals("POLICY_INVALID_INPUT", refusal.code());
        assertEquals(fieldError("/postType", "invalid_option", COPY.get("policy.error.typeInvalid")),
                refusal.fieldErrors().getFirst());
        verify(posts).isKnownPolicyType(99);
        verifyNoMoreInteractions(posts);
    }

    @Test
    void rejectsUnknownManagementGroupsUnsupportedLevelsAndEnforcesAuthorizationPermission() {
        post.setPostType(1);
        assertEquals("/managementGroups/unknown", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "managementGroups", JSONObject.of("unknown", "READ")), COPY))));
        assertEquals("/managementGroups/mcp", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "managementGroups", JSONObject.of("mcp", "CHANGE")), COPY))));
        assertEquals("/managementGroups/platform", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "managementGroups", JSONObject.of("platform", "READ")), COPY))));
        assertEquals("/postType", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "postType", 2), COPY))));
        assertEquals("/entryIds", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "entryIds", List.of("app-1/e1")), COPY))));

        UserDetail reader = new UserDetail();
        reader.setId("viewer");
        reader.setDomainId(DOMAIN);
        when(subjects.resolveRoles(DOMAIN, "viewer")).thenReturn(
                new RoleResolution(Set.of("viewer-role"), Set.of("viewer-role"), List.of(), Set.of(), Map.of(), false));
        store.setPolicies("viewer-role", List.of(new PolicyRef("viewer-role", "mgmt-read", PolicyKind.MANAGEMENT)));
        store.grantManagementGroup(DOMAIN, "mgmt-read", "authorization", ManagementOperations.Access.READ);

        ResponseStatusException forbidden = assertThrows(ResponseStatusException.class, () -> owner.save(reader,
                JSONObject.of("id", POST, "managementGroups", JSONObject.of("authorization", "READ")), COPY));
        assertEquals(HttpStatus.FORBIDDEN, forbidden.getStatusCode());
        verify(posts, never()).saveOrUpdate(any());
        verify(posts, never()).saveOrUpdate(any(), any());
    }

    @Test
    void readsAndSavesObjectGrantsAcrossAllKindsAndTiersAndRefusesDataContent() {
        post.setPostType(PolicyTypes.OBJECT);
        setupObjectAndDataCatalogs();

        // Pre-existing data permission rule that must survive object-grant saves
        SysDataPermission existingDataRule = dataRule("rule-1", 2, "{\"id\":1,\"amount\":2}");
        when(grants.getAllDataPermissionByPostId(POST, DOMAIN)).thenReturn(List.of(existingDataRule));

        JSONObject workbenchCatalog = JSONObject.of(
                "panels", List.of(Map.of("id", "panel-1", "label", "Sales Panel"), Map.of("id", "panel-2", "label", "Ops Panel")),
                "projections", List.of(Map.of("id", "proj-1", "label", "Order Projection")),
                "components", List.of(Map.of("id", "comp-1", "label", "Status Badge")),
                "agents", List.of(
                        Map.of("id", "agent-1", "label", "Support Agent"),
                        Map.of("id", "agent-2", "label", "Analyst Agent"),
                        Map.of("id", "agent-3", "label", "Admin Agent")));

        JSONObject savePayload = JSONObject.of(
                "id", POST,
                "panelGrants", JSONObject.of("panel-1", "use", "panel-2", "edit"),
                "projectionGrants", JSONObject.of("proj-1", "edit"),
                "componentGrants", JSONObject.of("comp-1", "use"),
                "applicationGrants", JSONObject.of("app-1", "edit"),
                "metricGrants", JSONObject.of("metric-1", "edit"),
                "readFunctionGrants", JSONObject.of("fn-1", "use"),
                "agentGrants", JSONObject.of("agent-1", "use", "agent-2", "view", "agent-3", "edit"),
                "createKinds", List.of("AGENT", "PANEL", "APPLICATION", "WORKFLOW", "TRIGGER"),
                "actionGrants", List.of(
                        JSONObject.of("actionId", "act-all", "scopeKind", "all"),
                        JSONObject.of("actionId", "act-scoped", "scopeKind", "assigned_to_self", "className", CLASS, "field", "assignee")),
                "actionEditGrants", JSONObject.of("act-scoped", "edit"),
                "workflowGrants", JSONObject.of("wf-resign", "edit"),
                "writeFunctionGrants", JSONObject.of("fn-write", "edit"),
                "triggerGrants", JSONObject.of("trigger-nightly", "edit"),
                "submittedFields", List.of(
                        "/panelGrants", "/projectionGrants", "/componentGrants", "/applicationGrants",
                        "/metricGrants", "/readFunctionGrants", "/agentGrants", "/createKinds",
                        "/actionGrants", "/actionEditGrants", "/workflowGrants",
                        "/writeFunctionGrants", "/triggerGrants"));

        assertEquals(POST, owner.save(actor, savePayload, COPY).getString("id"));
        verifyNoInteractions(grants); // an object policy never writes business data rules

        // Data content belongs to a business data policy and is refused here instead of being dropped.
        GovernancePanelRefusal dataRefused = assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "dataPermissions", JSONObject.of(CLASS, JSONObject.of() ),
                        "submittedFields", List.of("/dataPermissions")), COPY));
        assertEquals("/dataPermissions", field(dataRefused));

        List<ObjectGrant> stored = store.policyObjectGrants(DOMAIN, POST);
        // Submitting /entryIds directly writes entry ENTER grants in the same transaction.
        assertTrue(stored.stream().noneMatch(grant -> grant.target().kind() == Kind.ENTRY));
        owner.save(actor, JSONObject.of("id", POST, "entryIds", List.of("app-1/home"), "submittedFields", List.of("/entryIds")), COPY);
        assertTrue(store.policyObjectGrants(DOMAIN, POST).contains(
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.ENTRY, "app-1/home"), Verb.ENTER, null)));
        owner.save(actor, JSONObject.of("id", POST, "entryIds", List.of(), "submittedFields", List.of("/entryIds")), COPY);
        assertTrue(store.policyObjectGrants(DOMAIN, POST).stream().noneMatch(grant -> grant.target().kind() == Kind.ENTRY));
        GovernancePanelRefusal unknownEntry = assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "entryIds", List.of("app-1/unknown"), "submittedFields", List.of("/entryIds")), COPY));
        assertEquals("/entryIds", field(unknownEntry));
        // Single explicit tier stored per object; ladder expands on read.
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-1"), Verb.USE, null)));
        assertFalse(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-1"), Verb.EDIT, null)));
        assertFalse(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-2"), Verb.USE, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-2"), Verb.EDIT, null)));
        assertFalse(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PROJECTION, "proj-1"), Verb.USE, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PROJECTION, "proj-1"), Verb.EDIT, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.COMPONENT, "comp-1"), Verb.USE, null)));
        assertFalse(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.METRIC, "metric-1"), Verb.USE, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.METRIC, "metric-1"), Verb.EDIT, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.READ_FUNCTION, "fn-1"), Verb.USE, null)));

        // Agent 3 tiers: single explicit tier stored per agent (USE / VIEW / EDIT)
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-1"), Verb.USE, null)));
        assertFalse(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-1"), Verb.VIEW, null)));
        assertFalse(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-2"), Verb.USE, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-2"), Verb.VIEW, null)));
        assertFalse(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-2"), Verb.EDIT, null)));
        assertFalse(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-3"), Verb.USE, null)));
        assertFalse(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-3"), Verb.VIEW, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-3"), Verb.EDIT, null)));

        // Single createKinds checklist covers all creatable kinds including WORKFLOW
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, ""), Verb.CREATE, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PANEL, ""), Verb.CREATE, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.APPLICATION, ""), Verb.CREATE, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.WORKFLOW, ""), Verb.CREATE, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.TRIGGER, ""), Verb.CREATE, null)));

        // Edit-only dimensions
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.APPLICATION, "app-1"), Verb.EDIT, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.ACTION, "act-scoped"), Verb.EDIT, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.WORKFLOW, "wf-resign"), Verb.EDIT, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.WRITE_FUNCTION, "fn-write"), Verb.EDIT, null)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.TRIGGER, "trigger-nightly"), Verb.EDIT, null)));

        // Action scopes
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.ACTION, "act-all"), Verb.EXECUTE, GrantScope.ALL)));
        assertTrue(stored.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.ACTION, "act-scoped"), Verb.EXECUTE,
                new GrantScope(GrantScope.Kind.assigned_to_self, CLASS, "assignee"))));

        // Read back through form(actor, POST, null, workbenchCatalog, COPY)
        JSONObject reloaded = owner.form(actor, POST, null, workbenchCatalog, COPY);
        JSONObject entryField = fieldByPath(reloaded.getJSONArray("fields"), "/entryIds");
        var entryOptions = entryField.getJSONObject("control").getJSONArray("options").toJavaList(JSONObject.class);
        assertTrue(entryOptions.stream().anyMatch(option -> "agents/agents".equals(option.getString("value"))
                && "智能体平台".equals(option.getString("label"))));
        assertTrue(entryOptions.stream().anyMatch(option -> "agents/settings".equals(option.getString("value"))
                && "Settings".equals(option.getString("label"))));
        JSONObject values = reloaded.getJSONObject("values");
        assertTrue(values.getList("entryIds", String.class).isEmpty());
        assertEquals("use", values.getJSONObject("panelGrants").getString("panel-1"));
        assertEquals("edit", values.getJSONObject("panelGrants").getString("panel-2"));
        assertEquals("edit", values.getJSONObject("projectionGrants").getString("proj-1"));
        assertEquals("use", values.getJSONObject("componentGrants").getString("comp-1"));
        assertEquals("edit", values.getJSONObject("metricGrants").getString("metric-1"));
        assertEquals("use", values.getJSONObject("readFunctionGrants").getString("fn-1"));
        assertEquals("use", values.getJSONObject("agentGrants").getString("agent-1"));
        assertEquals("view", values.getJSONObject("agentGrants").getString("agent-2"));
        assertEquals("edit", values.getJSONObject("agentGrants").getString("agent-3"));
        assertEquals(List.of("AGENT", "APPLICATION", "PANEL", "TRIGGER", "WORKFLOW"), values.getList("createKinds", String.class));
        assertEquals("edit", values.getJSONObject("applicationGrants").getString("app-1"));
        assertEquals("edit", values.getJSONObject("actionEditGrants").getString("act-scoped"));
        assertEquals("edit", values.getJSONObject("workflowGrants").getString("wf-resign"));
        assertEquals("edit", values.getJSONObject("writeFunctionGrants").getString("fn-write"));
        assertEquals("edit", values.getJSONObject("triggerGrants").getString("trigger-nightly"));
        assertEquals(2, values.getJSONArray("actionGrants").size());
        assertFalse(values.containsKey("dataPermissions"));

        // The business data side of the same audience is a second policy of its own type.
        post.setPostType(PolicyTypes.BUSINESS_DATA);
        JSONObject dataValues = owner.form(actor, POST, null, workbenchCatalog, COPY).getJSONObject("values");
        assertEquals(JSONObject.of("id", 1, "amount", 2, "assignee", 0, "amount.total", 0),
                dataValues.getJSONObject("dataPermissions").getJSONObject(CLASS).getJSONObject("fieldPermissions"));
        owner.save(actor, JSONObject.of(
                "id", POST,
                "dataPermissions", JSONObject.of(CLASS, JSONObject.of("fieldPermissions", JSONObject.of("id", 1, "amount", 1, "amount.total", 0))),
                "submittedFields", List.of(CLASS_PATH + "/fieldPermissions")), COPY);
        verify(grants).saveOrUpdateDataPermission(any(), eq(DOMAIN));
        assertEquals(stored.size(), store.policyObjectGrants(DOMAIN, POST).size());
        post.setPostType(PolicyTypes.OBJECT);

        // Untouched legacy TRIGGER/VIEW row on the same policy is ignored when saving a changed panel (Item 3).
        var legacyTriggerView = new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.TRIGGER, "trigger-legacy"), Verb.VIEW, null);
        store.objectGrants.get(POST).add(legacyTriggerView);
        owner.save(actor, JSONObject.of(
                "id", POST,
                "panelGrants", JSONObject.of("panel-1", "edit", "panel-2", "edit"),
                "submittedFields", List.of("/panelGrants")), COPY);
        List<ObjectGrant> afterPartialSave = store.policyObjectGrants(DOMAIN, POST);
        assertTrue(afterPartialSave.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-1"), Verb.EDIT, null)));
        assertTrue(afterPartialSave.contains(legacyTriggerView));

        // Updating createKinds replaces creation grants while keeping object instance grants intact
        owner.save(actor, JSONObject.of(
                "id", POST,
                "createKinds", List.of("PANEL", "WORKFLOW"),
                "submittedFields", List.of("/createKinds")), COPY);
        List<ObjectGrant> afterCreatePatch = store.policyObjectGrants(DOMAIN, POST);
        assertFalse(afterCreatePatch.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, ""), Verb.CREATE, null)));
        assertTrue(afterCreatePatch.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PANEL, ""), Verb.CREATE, null)));
        assertTrue(afterCreatePatch.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.WORKFLOW, ""), Verb.CREATE, null)));
        assertFalse(afterCreatePatch.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.TRIGGER, ""), Verb.CREATE, null)));
        assertTrue(afterCreatePatch.contains(new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-3"), Verb.EDIT, null)));

        // Unknown create kind is refused, not dropped
        assertEquals("/createKinds", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "createKinds", List.of("SKILL"), "submittedFields", List.of("/createKinds")), COPY))));

        // Action scope validation: missing scopeKind / restricted scope on no-target action
        assertEquals("/actionGrants/0/scopeKind", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "actionGrants", List.of(JSONObject.of("actionId", "act-all"))), COPY))));
        assertEquals("/actionGrants/0/scopeKind", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "actionGrants", List.of(JSONObject.of("actionId", "act-all", "scopeKind", "assigned_to_self"))), COPY))));
        assertEquals("/actionGrants/0/field", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "actionGrants", List.of(JSONObject.of("actionId", "act-scoped", "scopeKind", "assigned_to_self"))), COPY))));
    }

    @Test
    void deleteRefusalKeepsReservedFirstAndChecksChildrenOnlyWhenNeeded() {
        when(domainMemberPolicy.isReservedPolicy(DOMAIN, POST)).thenReturn(true);
        assertEquals(COPY.get("policy.unavailable.domainMemberDefault"),
                owner.deleteRefusal(DOMAIN, POST, COPY).getString("reason"));
        verify(postDao, never()).queryList(eq(1), eq(1), any());

        when(domainMemberPolicy.isReservedPolicy(DOMAIN, POST)).thenReturn(false);
        when(postDao.queryList(eq(1), eq(1), any())).thenReturn(List.of(new SysPost()));
        assertEquals(COPY.get("policy.unavailable.hasChildren"),
                owner.deleteRefusal(DOMAIN, POST, COPY).getString("reason"));
        verify(postDao).queryList(eq(1), eq(1), any());
    }

    @Test
    void domainMemberDefaultObjectPolicyAllowsReadWriteButRefusesDeletion() {
        post.setPostType(PolicyTypes.OBJECT);
        post.setPostName("域成员默认对象策略");
        org.mockito.Mockito.doReturn(new PolicyRef("dm-role", POST, PolicyKind.OBJECT))
                .when(domainMemberPolicy).require(DOMAIN);
        when(domainMemberPolicy.isReservedPolicy(DOMAIN, POST)).thenReturn(true);
        setupObjectAndDataCatalogs();

        // Listed & recorded with default badge
        var page = new io.ontomato.dataengine.core.bean.Page<io.ontomato.dataengine.service.sys.bean.SysPostInfo>();
        io.ontomato.dataengine.service.sys.bean.SysPostInfo info = new io.ontomato.dataengine.service.sys.bean.SysPostInfo();
        info.setId(POST);
        info.setDomainId(DOMAIN);
        info.setPostName(post.getPostName());
        info.setPostType(PolicyTypes.OBJECT);
        page.setData(List.of(info));
        page.setTotalRows(1);
        when(posts.getPostPage(1, 20, null, DOMAIN)).thenReturn(page);

        when(domainMemberPolicy.reservedPolicyIds(DOMAIN, Set.of(POST))).thenReturn(Set.of(POST));
        JSONObject plain = owner.query(DOMAIN, null, 1, 20, COPY);
        verify(domainMemberPolicy, never()).reservedPolicyIds(any(), any());
        var list = owner.queryWithDeleteReasons(DOMAIN, null, 1, 20, COPY);
        assertEquals(plain, list.value());
        assertEquals(owner.deleteRefusal(DOMAIN, POST, COPY).getString("reason"), list.deleteReasons().get(POST));
        JSONObject queryRow = list.value().getJSONArray("rows").getJSONObject(0);
        assertTrue(queryRow.getJSONObject("fields").getBooleanValue("isDomainMemberDefault"));
        assertNotNull(queryRow.getJSONObject("fields").getString("defaultPolicyBadge"));

        JSONObject record = owner.record(DOMAIN, POST, COPY);
        assertTrue(record.getJSONObject("fields").getBooleanValue("isDomainMemberDefault"));

        // Can read and write object grants as an ordinary entry-and-object policy
        owner.save(actor, JSONObject.of("id", POST, "panelGrants", JSONObject.of("panel-1", "use"),
                "submittedFields", List.of("/panelGrants")), COPY);
        assertEquals("use",
                owner.form(actor, POST, null, COPY).getJSONObject("values").getJSONObject("panelGrants").getString("panel-1"));

        // Cannot be deleted
        assertEquals(COPY.get("policy.unavailable.domainMemberDefault"),
                owner.deleteRefusal(DOMAIN, POST, COPY).getString("reason"));
        GovernancePanelRefusal refused = assertThrows(GovernancePanelRefusal.class,
                () -> owner.delete(actor.getDomainId(), POST, COPY));
        assertEquals("POLICY_DOMAIN_MEMBER_DEFAULT", refused.code());
    }

    @Test
    void savesOnlyTheSubmittedDataFieldAndAllowsRemovalOfAnOldRow() {
        post.setPostType(PolicyTypes.BUSINESS_DATA);
        setupDataCatalog();
        SysDataPermission matrix = dataRule("matrix", 2, "{\"id\":1,\"amount\":1,\"amount.total\":9,\"gone\":2}");
        SysDataPermission row = dataRule("row", 1, "historical condition");
        when(grants.getAllDataPermissionByPostId(POST, DOMAIN)).thenReturn(List.of(matrix, row));
        JSONObject permissions = JSONObject.of(CLASS, JSONObject.of("fieldPermissions", JSONObject.of("id", 1, "amount", 2, "amount.total", 9),
                "rowPermission", ""));
        owner.save(actor, JSONObject.of("id", POST, "dataPermissions", permissions,
                "submittedFields", List.of(CLASS_PATH + "/fieldPermissions")), COPY);
        ArgumentCaptor<SysDataPermission> rule = ArgumentCaptor.forClass(SysDataPermission.class);
        verify(grants).saveOrUpdateDataPermission(rule.capture(), eq(DOMAIN));
        assertEquals(CLASS, rule.getValue().getClassName());
        assertEquals(JSONObject.of("id", 1, "amount", 2, "amount.total", 9), JSONObject.parseObject(rule.getValue().getPermission()));
        verify(grants, never()).deleteDataPermissionById(any(), any());

        owner.save(actor, JSONObject.of("id", POST, "dataPermissions", permissions,
                "submittedFields", List.of(CLASS_PATH + "/rowPermission")), COPY);
        verify(grants).deleteDataPermissionById("row", DOMAIN);

        // Caller's submitted primary-key value is ignored: with no granted non-PK fields, the matrix rule is deleted.
        clearInvocations(grants);
        owner.save(actor, JSONObject.of("id", POST, "dataPermissions",
                JSONObject.of(CLASS, JSONObject.of("fieldPermissions", JSONObject.of("id", 0)))), COPY);
        verify(grants).deleteDataPermissionById("matrix", DOMAIN);
    }

    @Test
    void aDerivedAttributeIsOfferedInItsOwnGroupNamingTheClassFieldItIsReadFrom() {
        post.setPostType(PolicyTypes.BUSINESS_DATA);
        setupDataCatalog();
        var source = new io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource(
                "empNo", "Employee", "wecom", "loginCode", "empNo", "exact");
        when(users.getPermissionAttributeCatalog(DOMAIN)).thenReturn(new PermissionAttributeCatalog(
                List.of(ParameterizedRowPermissionSvc.parameter("account", "userName")), List.of(),
                List.of(ParameterizedRowPermissionSvc.parameter("org", "self")),
                List.of(ParameterizedRowPermissionSvc.parameter("principal", "empNo", source))));

        JSONObject data = owner.form(actor, POST, null, COPY);

        JSONArray classFields = fieldByPath(data.getJSONArray("fields"), "/dataPermissions")
                .getJSONObject("control").getJSONArray("fields");
        JSONArray groups = control(control(classFields, 0).getJSONArray("fields"), 1).getJSONArray("variables");
        assertEquals(List.of("账号字段", "自定义属性", "派生属性", "组织字段", "当前对象属性"),
                groups.stream().map(JSONObject.class::cast).map(group -> group.getString("label")).toList());
        JSONObject derived = groups.getJSONObject(2).getJSONArray("items").getJSONObject(0);
        assertEquals("empNo（来自 Employee.empNo）", derived.getString("label"));
        assertEquals("{{principal.empNo}}", derived.getString("value"));
        assertEquals("数组", derived.getString("badge"));
    }

    @Test
    void rollsBackBasicChangesWhenTheOriginalDslRejectsTheRowCondition() {
        post.setPostType(PolicyTypes.BUSINESS_DATA);
        setupDataCatalog();
        ParameterizedRowPermissionSvc validator = new ParameterizedRowPermissionSvc(admin, null, null, null, null);
        doAnswer(call -> {
            SysDataPermission rule = call.getArgument(0);
            validator.validate(rule.getClassName(), rule.getPermission(), DOMAIN);
            return "saved-rule";
        }).when(grants).saveOrUpdateDataPermission(any(), eq(DOMAIN));

        PlatformTransactionManager manager = mock(PlatformTransactionManager.class);
        SimpleTransactionStatus transaction = new SimpleTransactionStatus();
        when(manager.getTransaction(any())).thenReturn(transaction);
        ProxyFactory proxy = new ProxyFactory(owner);
        proxy.addAdvice(new TransactionInterceptor(manager, new AnnotationTransactionAttributeSource()));
        PermissionPolicyGovernancePanelSvc transactional = (PermissionPolicyGovernancePanelSvc) proxy.getProxy();
        JSONObject input = JSONObject.of("id", POST, "postName", "Renamed", "dataPermissions",
                JSONObject.of(CLASS, JSONObject.of("rowPermission", "{}")));
        GovernancePanelRefusal rejected = assertThrows(GovernancePanelRefusal.class, () -> transactional.save(actor, input, COPY));
        assertEquals(CLASS_PATH + "/rowPermission", field(rejected));
        assertTrue(rejected.getMessage().contains("top level"));
        var writes = inOrder(manager, posts, grants);
        writes.verify(manager).getTransaction(any());
        writes.verify(posts).saveOrUpdate(any(), eq("zh-CN"));
        writes.verify(grants).saveOrUpdateDataPermission(any(), eq(DOMAIN));
        writes.verify(manager).rollback(transaction);

        input.getJSONObject("dataPermissions").getJSONObject(CLASS).put("rowPermission", """
                {"operator":"logic","and":[{"field":"amount","operator":"=","value":12}]}
                """);
        assertEquals(POST, transactional.save(actor, input, COPY).getString("id"));
        verify(manager).commit(transaction);

        doThrow(new IllegalStateException("DB connection lost")).when(grants).saveOrUpdateDataPermission(any(), eq(DOMAIN));
        assertThrows(IllegalStateException.class, () -> transactional.save(actor, input, COPY));
    }

    @Test
    void rejectsUnconfiguredAddedDataClassesWithoutWritingAndSavesOnceRemovedOrConfigured() {
        post.setPostType(PolicyTypes.BUSINESS_DATA);
        when(admin.getJSONRule(DOMAIN)).thenReturn(JSONObject.parseObject("""
                {"classDef":[
                    {"className":"org","showName":"组织机构","attrs":[{"name":"id","type":"varchar","primaryKey":true},{"name":"name","type":"varchar"}]},
                    {"className":"person","showName":"教职工","attrs":[{"name":"id","type":"varchar","primaryKey":true},{"name":"name","type":"varchar"}]},
                    {"className":"tech_duty","showName":"职称变动记录","attrs":[{"name":"id","type":"varchar","primaryKey":true},{"name":"duty","type":"varchar"}]}
                ]}
                """));
        when(users.getPermissionAttributeCatalog(DOMAIN)).thenReturn(new PermissionAttributeCatalog(
                List.of(), List.of(), List.of(), List.of()));
        when(grants.getAllDataPermissionByPostId(POST, DOMAIN)).thenReturn(List.of());

        // Add 3 classes, configure only person, leave org and tech_duty all-zero -> refused, naming both, nothing written.
        JSONObject partial = JSONObject.of(
                "org", JSONObject.of("fieldPermissions", JSONObject.of("id", 0, "name", 0), "rowPermission", ""),
                "person", JSONObject.of("fieldPermissions", JSONObject.of("id", 0, "name", 1), "rowPermission", ""),
                "tech_duty", JSONObject.of("fieldPermissions", JSONObject.of("id", 0, "duty", 0), "rowPermission", ""));
        GovernancePanelRefusal refused = assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor,
                JSONObject.of("id", POST, "dataPermissions", partial, "submittedFields", List.of("/dataPermissions")), COPY));
        assertEquals("/dataPermissions", field(refused));
        assertTrue(refused.getMessage().contains("组织机构"), refused.getMessage());
        assertTrue(refused.getMessage().contains("职称变动记录"), refused.getMessage());
        assertFalse(refused.getMessage().contains("教职工"), refused.getMessage());
        verify(grants, never()).saveOrUpdateDataPermission(any(), any());

        // Remove the 2 unconfigured classes and save -> succeeds, persisting person with primary key automatically visible.
        JSONObject onlyPerson = JSONObject.of(
                "person", JSONObject.of("fieldPermissions", JSONObject.of("id", 0, "name", 1), "rowPermission", ""));
        owner.save(actor, JSONObject.of("id", POST, "dataPermissions", onlyPerson,
                "submittedFields", List.of("/dataPermissions")), COPY);
        ArgumentCaptor<SysDataPermission> savedSingle = ArgumentCaptor.forClass(SysDataPermission.class);
        verify(grants, times(1)).saveOrUpdateDataPermission(savedSingle.capture(), eq(DOMAIN));
        assertEquals("person", savedSingle.getValue().getClassName());
        assertEquals(JSONObject.of("id", 1, "name", 1), JSONObject.parseObject(savedSingle.getValue().getPermission()));

        // Configure all 3 classes and save -> all 3 persisted, each with primary key visible.
        clearInvocations(grants);
        JSONObject allThree = JSONObject.of(
                "org", JSONObject.of("fieldPermissions", JSONObject.of("id", 0, "name", 1), "rowPermission", ""),
                "person", JSONObject.of("fieldPermissions", JSONObject.of("id", 0, "name", 1), "rowPermission", ""),
                "tech_duty", JSONObject.of("fieldPermissions", JSONObject.of("id", 0, "duty", 1), "rowPermission", ""));
        owner.save(actor, JSONObject.of("id", POST, "dataPermissions", allThree,
                "submittedFields", List.of("/dataPermissions")), COPY);
        ArgumentCaptor<SysDataPermission> savedAll = ArgumentCaptor.forClass(SysDataPermission.class);
        verify(grants, times(3)).saveOrUpdateDataPermission(savedAll.capture(), eq(DOMAIN));
        Map<String, JSONObject> byClass = savedAll.getAllValues().stream()
                .collect(java.util.stream.Collectors.toMap(SysDataPermission::getClassName,
                        rule -> JSONObject.parseObject(rule.getPermission())));
        assertEquals(JSONObject.of("id", 1, "name", 1), byClass.get("org"));
        assertEquals(JSONObject.of("id", 1, "name", 1), byClass.get("person"));
        assertEquals(JSONObject.of("id", 1, "duty", 1), byClass.get("tech_duty"));
    }

    @Test
    void primaryKeyFollowsClassVisibilityOnDescribeSaveAndQueryPermissions() {
        post.setPostType(PolicyTypes.BUSINESS_DATA);
        when(admin.getJSONRule(DOMAIN)).thenReturn(JSONObject.parseObject("""
                {"classDef":[
                    {"className":"person","showName":"教职工","attrs":[{"name":"id","type":"varchar","primaryKey":true},{"name":"name","type":"varchar"}]},
                    {"className":"org","showName":"组织机构","attrs":[{"name":"id","type":"varchar","primaryKey":true},{"name":"name","type":"varchar"}]}
                ]}
                """));
        when(users.getPermissionAttributeCatalog(DOMAIN)).thenReturn(new PermissionAttributeCatalog(
                List.of(), List.of(), List.of(), List.of()));
        when(grants.getAllDataPermissionByPostId(POST, DOMAIN)).thenReturn(List.of());

        // Save a new class with one visible field (caller sends id=0) -> server writes id=1 so restricted accounts can read object detail.
        owner.save(actor, JSONObject.of("id", POST, "dataPermissions", JSONObject.of(
                "person", JSONObject.of("fieldPermissions", JSONObject.of("id", 0, "name", 1), "rowPermission", "")),
                "submittedFields", List.of("/dataPermissions")), COPY);
        ArgumentCaptor<SysDataPermission> saved = ArgumentCaptor.forClass(SysDataPermission.class);
        verify(grants).saveOrUpdateDataPermission(saved.capture(), eq(DOMAIN));
        assertEquals(JSONObject.of("id", 1, "name", 1), JSONObject.parseObject(saved.getValue().getPermission()));

        // Verify QueryPermissions: granted class exposes primary key for detail; ungranted class exposes neither class nor primary key.
        var effective = new io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission();
        var personFields = new io.ontomato.dataengine.service.sys.bean.permission.FieldPermission("person");
        personFields.mergePermission(saved.getValue().getPermission());
        effective.addFieldPermission(personFields);
        assertTrue(io.ontomato.dataengine.service.QueryPermissions.classAllowed(effective, "person"));
        assertTrue(io.ontomato.dataengine.service.QueryPermissions.allowed(
                effective, "person", "id", io.ontomato.dataengine.service.QueryPermissions.Use.DETAIL));
        assertTrue(io.ontomato.dataengine.service.QueryPermissions.allowed(
                effective, "person", "name", io.ontomato.dataengine.service.QueryPermissions.Use.DETAIL));
        assertFalse(io.ontomato.dataengine.service.QueryPermissions.classAllowed(effective, "org"));
        assertFalse(io.ontomato.dataengine.service.QueryPermissions.allowed(
                effective, "org", "id", io.ontomato.dataengine.service.QueryPermissions.Use.DETAIL));

        // Clearing all non-PK fields on an already-saved class removes the class's matrix rule (primary key becomes invisible too).
        SysDataPermission storedMatrix = dataRule("m-person", 2, "{\"id\":1,\"name\":1}");
        storedMatrix.setClassName("person");
        when(grants.getAllDataPermissionByPostId(POST, DOMAIN)).thenReturn(List.of(storedMatrix));
        clearInvocations(grants);
        owner.save(actor, JSONObject.of("id", POST, "dataPermissions", JSONObject.of(
                "person", JSONObject.of("fieldPermissions", JSONObject.of("id", 1, "name", 0), "rowPermission", "")),
                "submittedFields", List.of("/dataPermissions")), COPY);
        verify(grants).deleteDataPermissionById("m-person", DOMAIN);
        verify(grants, never()).saveOrUpdateDataPermission(any(), any());

        // Legacy saved matrix missing primary key displays id=1 on form read and writes id=1 when saved once.
        SysDataPermission legacyMatrix = dataRule("m-legacy", 2, "{\"name\":1}");
        legacyMatrix.setClassName("person");
        when(grants.getAllDataPermissionByPostId(POST, DOMAIN)).thenReturn(List.of(legacyMatrix));
        JSONObject legacyForm = owner.form(actor, POST, null, COPY);
        assertEquals(JSONObject.of("id", 1, "name", 1),
                legacyForm.getJSONObject("values").getJSONObject("dataPermissions")
                        .getJSONObject("person").getJSONObject("fieldPermissions"));
        assertFalse(legacyForm.getJSONObject("values").getJSONObject("dataPermissions").containsKey("org"));

        // An added-but-unconfigured class staged in draft is excluded from dataClassCandidates until removed.
        JSONObject withDraftOrg = JSONObject.of("dataPermissions", JSONObject.of(
                "org", JSONObject.of("fieldPermissions", JSONObject.of("id", 0, "name", 0), "rowPermission", "")));
        assertTrue(owner.dataClassCandidates(DOMAIN, POST, withDraftOrg, null, COPY).getJSONArray("options").isEmpty());
        assertEquals(1, owner.dataClassCandidates(DOMAIN, POST, JSONObject.of("dataPermissions", new JSONObject()), null, COPY)
                .getJSONArray("options").size());
    }

    private void setupDataCatalog() {
        when(admin.getJSONRule(DOMAIN)).thenReturn(JSONObject.parseObject("""
                {"classDef":[{"className":"Sales/Order~UK","showName":"Orders","attrs":[
                    {"name":"id","type":"varchar","primaryKey":true},
                    {"name":"amount","type":"decimal","indicators":[{"name":"total","desc":"Total"}]}]},
                    {"className":"Customer","attrs":[]}]}
                """));
        when(users.getPermissionAttributeCatalog(DOMAIN)).thenReturn(new PermissionAttributeCatalog(
                List.of(ParameterizedRowPermissionSvc.parameter("account", "userName")), List.of(),
                List.of(ParameterizedRowPermissionSvc.parameter("org", "self")), List.of()));
    }

    private void setupObjectAndDataCatalogs() {
        when(admin.getJSONRule(DOMAIN)).thenReturn(JSONObject.parseObject("""
                {"classDef":[{"className":"Sales/Order~UK","showName":"Orders","attrs":[
                    {"name":"id","type":"varchar","primaryKey":true},
                    {"name":"assignee","type":"varchar","enable":true},
                    {"name":"amount","type":"decimal","indicators":[{"name":"total","desc":"Total"}]}]},
                    {"className":"Customer","attrs":[]}]}
                """));
        when(users.getPermissionAttributeCatalog(DOMAIN)).thenReturn(new PermissionAttributeCatalog(
                List.of(ParameterizedRowPermissionSvc.parameter("account", "userName")), List.of(),
                List.of(ParameterizedRowPermissionSvc.parameter("org", "self")), List.of()));

        JSONObject app = JSONObject.of(
                "id", "app-1",
                "domainId", DOMAIN,
                "names", JSONObject.of("zh-CN", "销售应用", "en", "Sales App"),
                "entry", JSONObject.of("renderer", "panels", "path", "/applications/app-1"),
                "groups", List.of(new ApplicationCatalog.Group("main", Map.of("zh-CN", "核心", "en", "Core"), 1)),
                "panelUses", List.of(new ApplicationPanelUse(
                        "home", "home", "panel-1", "/applications/app-1/home",
                        null, Map.of("zh-CN", "首页", "en", "Home"), null, null, "main")));
        var agents = JSONObject.of("id", "agents", "names", JSONObject.of("zh-CN", "智能体平台"),
                "entry", JSONObject.of("renderer", "agents", "entryKey", "agents", "home", "/agents/chat"),
                "panelUses", List.of(new ApplicationPanelUse("settings", "settings", "agent-settings",
                        "/agents/settings", null, Map.of("en", "Settings"))));
        when(applications.entriesInDomain(DOMAIN)).thenCallRealMethod();
        when(applications.all()).thenReturn(List.of(app, agents));

        Workflow resignation = new Workflow();
        resignation.setId("wf-resign");
        resignation.setName("离校审批");
        resignation.setDomainId(DOMAIN);
        when(workflowDao.queryList(null, DOMAIN)).thenReturn(List.of(resignation));

        Function writeFn = new Function();
        writeFn.setId("fn-write");
        writeFn.setName("Order Writer");
        writeFn.setOperation(Function.OPERATION_WRITE);
        writeFn.setDomainId(DOMAIN);
        when(functionDao.queryList(Function.OPERATION_WRITE, null, DOMAIN)).thenReturn(List.of(writeFn));

        Trigger nightly = mock(Trigger.class);
        when(nightly.id()).thenReturn("trigger-nightly");
        when(nightly.definition()).thenReturn(new TaskDefinition(
                "Nightly Sync", null, null, null, null, "UTC", null, null, "action", "posting"));
        when(platformTasks.policyTargets(any(SubjectContext.class))).thenReturn(List.of(nightly));

        MetricView metric = new MetricView();
        metric.setId("metric-1");
        metric.setName("Revenue");
        metric.setDomainId(DOMAIN);
        when(metricViewDao.queryList(null, null, null, DOMAIN)).thenReturn(List.<Object[]>of(new Object[] { metric }));

        Function fn = new Function();
        fn.setId("fn-1");
        fn.setName("Order Lookup");
        fn.setOperation(Function.OPERATION_READ);
        fn.setDomainId(DOMAIN);
        when(functionDao.queryList(Function.OPERATION_READ, null, DOMAIN)).thenReturn(List.of(fn));

        Action actAll = new Action();
        actAll.setId("act-all");
        actAll.setName("Sync All");
        actAll.setDomainId(DOMAIN);
        actAll.setStatus(Action.STATUS_PUBLISHED);
        Action actScoped = new Action();
        actScoped.setId("act-scoped");
        actScoped.setName("Approve Order");
        actScoped.setDomainId(DOMAIN);
        actScoped.setStatus(Action.STATUS_PUBLISHED);
        actScoped.setTarget(new ActionTarget(CLASS, "id"));
        when(actionDao.queryList(null, null, null, DOMAIN)).thenReturn(List.of(new Object[] { actAll }, new Object[] { actScoped }));
        when(actionDao.queryById("act-all")).thenReturn(new Object[] { actAll });
        when(actionDao.queryById("act-scoped")).thenReturn(new Object[] { actScoped });
    }

    private static SysPost policy(String id, String name, String parentId, int sort) {
        SysPost item = new SysPost();
        item.setId(id);
        item.setPostName(name);
        item.setDomainId(DOMAIN);
        item.setPostType(1);
        item.setParentId(parentId);
        item.setSort(sort);
        return item;
    }

    private static SysDataPermission dataRule(String id, int type, String text) {
        SysDataPermission rule = new SysDataPermission();
        rule.setId(id);
        rule.setClassName(CLASS);
        rule.setDataType(type);
        rule.setPermission(text);
        return rule;
    }

    /** The contract's strict key sets for the two controls that carry child fields. */
    private static final Set<String> ARRAY_CONTROL_KEYS = Set.of(
            "kind", "defaultItem", "itemKeyPath", "presentation", "columns", "numbered", "reorderable",
            "fixedRows", "addLabel", "emptyText", "itemFields");
    private static final Set<String> OBJECT_CONTROL_KEYS = Set.of(
            "kind", "defaultObject", "variantBy", "columns", "presentation", "fields", "variants");

    /**
     * The two repositories describe the same panel form contract; a child-field key written under the wrong shape
     * only showed up as a blank page on 128. Walk every produced control the way the contract reads it: object rows
     * carry `itemFields`, plain objects carry `fields`, each accepts only its own strict key set, and both recurse.
     */
    private static void assertControlsMatchFormContract(JSONArray fields) {
        for (Object item : fields) {
            JSONObject field = (JSONObject) item;
            JSONObject control = field.getJSONObject("control");
            assertNotNull(control, "Field " + field.getString("path") + " has no control");
            String kind = control.getString("kind");
            assertNotNull(kind, "Field " + field.getString("path") + " control has no kind");
            if ("object-array".equals(kind)) {
                assertContractKeys(control, ARRAY_CONTROL_KEYS, field.getString("path"));
                JSONArray children = control.getJSONArray("itemFields");
                assertNotNull(children, "object-array at " + field.getString("path") + " needs itemFields");
                assertControlsMatchFormContract(children);
            } else if ("object".equals(kind)) {
                assertContractKeys(control, OBJECT_CONTROL_KEYS, field.getString("path"));
                JSONArray children = control.getJSONArray("fields");
                assertNotNull(children, "object at " + field.getString("path") + " needs fields");
                assertControlsMatchFormContract(children);
            }
            JSONObject variants = control.getJSONObject("variants");
            if (variants != null) {
                for (String variant : variants.keySet()) {
                    assertControlsMatchFormContract(variants.getJSONArray(variant));
                }
            }
        }
    }

    private static void assertContractKeys(JSONObject control, Set<String> allowed, String path) {
        for (String key : control.keySet()) {
            assertTrue(allowed.contains(key),
                    "control '" + control.getString("kind") + "' at " + path + " carries a key the contract rejects: " + key);
        }
    }

    private static JSONObject control(JSONArray fields, int index) {
        return fields.getJSONObject(index).getJSONObject("control");
    }

    private static JSONObject fieldByPath(JSONArray fields, String path) {
        return fields.stream().map(JSONObject.class::cast)
                .filter(f -> path.equals(f.getString("path")))
                .findFirst()
                .orElseThrow(() -> new AssertionError("Missing field " + path));
    }

    private static List<String> paths(JSONArray fields) {
        return fields.stream().map(JSONObject.class::cast).map(field -> field.getString("path")).toList();
    }

    private static String field(GovernancePanelRefusal refusal) {
        JSONObject envelope = new JSONObject();
        refusal.writeTo(envelope);
        return envelope.getJSONArray("errors").getJSONObject(0).getString("field");
    }

    @Test
    void restrictsDefaultMemberPolicyFormOptionsCandidatesAndValidationToGrantableVerbs() {
        post.setPostType(PolicyTypes.OBJECT);
        store.setObjectGrantRestrictions(POST, Map.of(
                Verb.VIEW, "The default domain policy cannot grant VIEW or EDIT.",
                Verb.EDIT, "The default domain policy cannot grant VIEW or EDIT."));
        when(applications.entriesInDomain(DOMAIN)).thenReturn(List.of());
        when(applications.all()).thenReturn(List.of(JSONObject.of("id", "app-1", "domainId", DOMAIN, "names", JSONObject.of("zh-CN", "应用一"))));
        Action action = new Action();
        action.setId("act-1");
        action.setDomainId(DOMAIN);
        action.setName("动作一");
        action.setStatus(Action.STATUS_PUBLISHED);
        when(actionDao.queryList(null, null, null, DOMAIN)).thenReturn(List.<Object[]>of(new Object[] { action }));
        when(actionDao.queryById("act-1")).thenReturn(new Object[] { action });
        Workflow workflow = new Workflow();
        workflow.setId("wf-1");
        workflow.setDomainId(DOMAIN);
        workflow.setName("流程一");
        when(workflowDao.queryList(null, DOMAIN)).thenReturn(List.of(workflow));
        Function writeFn = new Function();
        writeFn.setId("wfn-1");
        writeFn.setDomainId(DOMAIN);
        writeFn.setName("写函数一");
        when(functionDao.queryList(Function.OPERATION_WRITE, null, DOMAIN)).thenReturn(List.of(writeFn));

        JSONObject workbenchCatalog = JSONObject.of(
                "panels", JSONArray.of(JSONObject.of("id", "panel-1", "label", "面板一")),
                "projections", JSONArray.of(JSONObject.of("id", "proj-1", "label", "投影一")),
                "components", JSONArray.of(JSONObject.of("id", "comp-1", "label", "组件一")),
                "agents", JSONArray.of(JSONObject.of("id", "agent-1", "label", "智能体一")));

        JSONObject zhForm = owner.form(actor, POST, null, workbenchCatalog, COPY);
        assertControlsMatchFormContract(zhForm.getJSONArray("fields"));
        String zhNotice = zhForm.getJSONObject("values").getString("grantRestrictionNotice");
        assertEquals("当前策略不可授予查看、编辑权限，仅提供允许授予的权限档位。", zhNotice);

        // Vocabulary strips restricted VIEW and EDIT verbs while preserving USE, EXECUTE, ENTER, CREATE.
        Map<String, JSONObject> vocabByKind = new LinkedHashMap<>();
        for (Object tab : zhForm.getJSONObject("values").getJSONArray("grantVocabulary")) {
            for (Object kindObj : ((JSONObject) tab).getJSONArray("kinds")) {
                JSONObject kind = (JSONObject) kindObj;
                vocabByKind.put(kind.getString("kind"), kind);
            }
        }
        assertEquals(List.of("CREATE", "USE"), vocabByKind.get("PANEL").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "USE"), vocabByKind.get("AGENT").getList("verbs", String.class));
        assertEquals(List.of("CREATE"), vocabByKind.get("APPLICATION").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "EXECUTE"), vocabByKind.get("ACTION").getList("verbs", String.class));
        assertEquals(List.of("CREATE"), vocabByKind.get("WORKFLOW").getList("verbs", String.class));
        assertEquals(List.of("CREATE"), vocabByKind.get("WRITE_FUNCTION").getList("verbs", String.class));
        assertEquals(List.of("CREATE", "USE"), vocabByKind.get("TRIGGER").getList("verbs", String.class));

        // Product & capability matrices offering USE drop EDIT / VIEW tiers and explain the restriction.
        for (String path : List.of("/panelGrants", "/projectionGrants", "/componentGrants",
                "/metricGrants", "/readFunctionGrants", "/triggerGrants", "/agentGrants")) {
            JSONObject field = fieldByPath(zhForm.getJSONArray("fields"), path);
            assertFalse(field.getBooleanValue("readOnly"), path);
            List<String> optionValues = field.getJSONObject("control").getJSONArray("options").stream()
                    .map(JSONObject.class::cast).map(opt -> opt.getString("value")).toList();
            assertEquals(List.of("none", "use"), optionValues, path);
            assertNotNull(field.getString("help"), path);
            assertTrue(field.getString("help").contains("编辑"), path);
        }
        assertTrue(fieldByPath(zhForm.getJSONArray("fields"), "/agentGrants").getString("help").contains("查看"));

        // Edit-only matrices become read-only with only "none" and field help, while leaving
        // readOnlyReason empty so ObjectForm does not hoist a second narrower banner above the card.
        for (String path : List.of("/applicationGrants", "/actionEditGrants", "/workflowGrants", "/writeFunctionGrants")) {
            JSONObject field = fieldByPath(zhForm.getJSONArray("fields"), path);
            assertTrue(field.getBooleanValue("readOnly"), path);
            List<String> optionValues = field.getJSONObject("control").getJSONArray("options").stream()
                    .map(JSONObject.class::cast).map(opt -> opt.getString("value")).toList();
            assertEquals(List.of("none"), optionValues, path);
            assertNull(field.getString("readOnlyReason"), path);
            assertNotNull(field.getString("help"), path);
            assertTrue(field.getString("help").contains("编辑"), path);
        }
        Map<String, Long> readOnlyReasonCounts = zhForm.getJSONArray("fields").stream()
                .map(JSONObject.class::cast)
                .filter(f -> f.getBooleanValue("readOnly") && f.getString("readOnlyReason") != null)
                .collect(java.util.stream.Collectors.groupingBy(
                        f -> f.getString("readOnlyReason"), java.util.stream.Collectors.counting()));
        assertTrue(readOnlyReasonCounts.values().stream().noneMatch(count -> count > 1),
                "Restricted object-grant fields must not trigger a duplicate ObjectForm sharedReadOnlyReasons banner");

        // English locale carries localized restriction copy too.
        JSONObject enForm = owner.form(actor, POST, null, workbenchCatalog, GovernancePanelCopy.of("en"));
        assertEquals("This policy cannot grant View, Edit; only supported permission tiers are shown.",
                enForm.getJSONObject("values").getString("grantRestrictionNotice"));

        // Candidates omit edit-only fields while keeping grantable fields and creation kinds.
        assertEquals(0, owner.objectGrantCandidates(actor, POST, "applicationGrants", null, null, workbenchCatalog, COPY).getIntValue("total"));
        assertEquals(0, owner.objectGrantCandidates(actor, POST, "actionEditGrants", null, null, workbenchCatalog, COPY).getIntValue("total"));
        assertEquals(0, owner.objectGrantCandidates(actor, POST, "workflowGrants", null, null, workbenchCatalog, COPY).getIntValue("total"));
        assertEquals(0, owner.objectGrantCandidates(actor, POST, "writeFunctionGrants", null, null, workbenchCatalog, COPY).getIntValue("total"));
        assertEquals(1, owner.objectGrantCandidates(actor, POST, "panelGrants", null, null, workbenchCatalog, COPY).getIntValue("total"));
        assertEquals(1, owner.objectGrantCandidates(actor, POST, "actionGrants", null, null, workbenchCatalog, COPY).getIntValue("total"));
        assertTrue(owner.objectGrantCandidates(actor, POST, "createKinds", null, null, workbenchCatalog, COPY).getIntValue("total") > 0);

        // Submitting a restricted tier is refused at form validation with a localized field error.
        assertEquals("/panelGrants", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor, JSONObject.of(
                "id", POST, "panelGrants", JSONObject.of("panel-1", "edit"),
                "submittedFields", List.of("/panelGrants")), COPY))));
        assertEquals("/agentGrants", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor, JSONObject.of(
                "id", POST, "agentGrants", JSONObject.of("agent-1", "view"),
                "submittedFields", List.of("/agentGrants")), COPY))));
        assertEquals("/triggerGrants", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor, JSONObject.of(
                "id", POST, "triggerGrants", JSONObject.of("trig-1", "edit"),
                "submittedFields", List.of("/triggerGrants")), COPY))));
        assertEquals("/applicationGrants", field(assertThrows(GovernancePanelRefusal.class, () -> owner.save(actor, JSONObject.of(
                "id", POST, "applicationGrants", JSONObject.of("app-1", "edit"),
                "submittedFields", List.of("/applicationGrants")), COPY))));

        // Allowed grants save cleanly on the default member policy.
        owner.save(actor, JSONObject.of(
                "id", POST,
                "panelGrants", JSONObject.of("panel-1", "use"),
                "agentGrants", JSONObject.of("agent-1", "use"),
                "createKinds", List.of("PANEL"),
                "submittedFields", List.of("/panelGrants", "/agentGrants", "/createKinds")), COPY);
        assertEquals(Set.of(
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PANEL, "panel-1"), Verb.USE, null),
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.AGENT, "agent-1"), Verb.USE, null),
                new ObjectGrant(POST, new ObjectTarget(DOMAIN, Kind.PANEL, ""), Verb.CREATE, null)),
                store.objectGrants.get(POST));

        // Regular object policy (no restrictions) offers single-tier ladder options and no restriction notice.
        store.setObjectGrantRestrictions(POST, Map.of());
        JSONObject regularForm = owner.form(actor, POST, null, workbenchCatalog, COPY);
        assertEquals("", regularForm.getJSONObject("values").getString("grantRestrictionNotice"));
        assertEquals(List.of("none", "use", "edit"),
                fieldByPath(regularForm.getJSONArray("fields"), "/panelGrants")
                        .getJSONObject("control").getJSONArray("options").stream()
                        .map(JSONObject.class::cast).map(opt -> opt.getString("value")).toList());
        assertEquals(List.of("none", "use", "view", "edit"),
                fieldByPath(regularForm.getJSONArray("fields"), "/agentGrants")
                        .getJSONObject("control").getJSONArray("options").stream()
                        .map(JSONObject.class::cast).map(opt -> opt.getString("value")).toList());
        assertEquals(List.of("none", "use", "edit"),
                fieldByPath(regularForm.getJSONArray("fields"), "/triggerGrants")
                        .getJSONObject("control").getJSONArray("options").stream()
                        .map(JSONObject.class::cast).map(opt -> opt.getString("value")).toList());
        assertFalse(fieldByPath(regularForm.getJSONArray("fields"), "/applicationGrants").getBooleanValue("readOnly"));
    }

    @Test
    void objectPolicyOptionsReturnsOnlyNonReservedObjectPolicies() {
        var jdbc = new JdbcTemplate(new org.springframework.jdbc.datasource.DriverManagerDataSource(
                "jdbc:h2:mem:" + java.util.UUID.randomUUID() + ";MODE=PostgreSQL;DB_CLOSE_DELAY=-1", "sa", ""));
        jdbc.execute("CREATE TABLE sys_post (id VARCHAR(64) PRIMARY KEY, domain_id VARCHAR(64) NOT NULL, post_type INT NOT NULL, post_name VARCHAR(255))");
        jdbc.execute("CREATE TABLE sys_role (id VARCHAR(64) PRIMARY KEY, domain_id VARCHAR(64) NOT NULL, role_type INT NOT NULL)");
        jdbc.execute("CREATE TABLE sys_role_post_rlt (role_id VARCHAR(64) NOT NULL, post_id VARCHAR(64) NOT NULL, post_type INT NOT NULL)");
        jdbc.update("""
                INSERT INTO sys_post (id, domain_id, post_type, post_name) VALUES
                    ('p-mgmt', ?, ?, 'Admin Management'),
                    ('p-data', ?, ?, 'Business Data'),
                    ('p-domain-default', ?, ?, 'Domain Member Default'),
                    ('p-obj-b', ?, ?, 'Beta Object Policy'),
                    ('p-obj-a', ?, ?, 'Alpha Object Policy'),
                    ('p-other-domain', 'other', ?, 'Other Domain Policy')
                """,
                DOMAIN, PolicyTypes.MANAGEMENT,
                DOMAIN, PolicyTypes.BUSINESS_DATA,
                DOMAIN, PolicyTypes.OBJECT,
                DOMAIN, PolicyTypes.OBJECT,
                DOMAIN, PolicyTypes.OBJECT,
                PolicyTypes.OBJECT);
        jdbc.update("INSERT INTO sys_role (id, domain_id, role_type) VALUES ('r-member', ?, ?)", DOMAIN, DomainMemberPolicy.ROLE_TYPE);
        jdbc.update("INSERT INTO sys_role_post_rlt (role_id, post_id, post_type) VALUES ('r-member', 'p-domain-default', ?)", PolicyTypes.OBJECT);

        DomainMemberPolicy realMembers = new DomainMemberPolicy(jdbc);
        JdbcAuthorizationStore realStore = new JdbcAuthorizationStore(jdbc, realMembers);
        AuthorizationPolicies realPolicies = new AuthorizationPolicies(
                realStore, managementOperations, authorizationService, actionDao, admin, null, null, null);
        PermissionPolicyGovernancePanelSvc panelOwner = new PermissionPolicyGovernancePanelSvc(
                posts, dataForm, objectForm, authorizationService, realPolicies, realStore, realMembers,
                postDao, roleDao, roles, dataDao, workflowStepGrantDao, actionDao,
                mock(MemberPermissionPolicyDirectory.class), objectPermissionService);

        JSONObject result = panelOwner.objectPolicyOptions(DOMAIN, COPY);
        assertEquals(2, result.getIntValue("total"));
        List<String> values = result.getJSONArray("options").stream()
                .map(JSONObject.class::cast)
                .map(opt -> opt.getString("value"))
                .toList();
        assertEquals(List.of("p-obj-a", "p-obj-b"), values);
        assertEquals(COPY.get("policy.type.object"),
                result.getJSONArray("options").getJSONObject(0).getString("description"));
    }

    private static final class InMemoryAuthorizationStore extends JdbcAuthorizationStore {
        private final Map<String, List<PolicyRef>> rolePolicies = new LinkedHashMap<>();
        private final Map<String, Map<String, ManagementOperations.Access>> managementGroups = new LinkedHashMap<>();
        private final Map<String, Set<ObjectGrant>> objectGrants = new LinkedHashMap<>();
        private final Map<String, Map<Verb, String>> restrictionsByPolicy = new LinkedHashMap<>();
        private Map<String, Long> pendingCounts = Map.of();

        InMemoryAuthorizationStore() {
            super(mock(JdbcTemplate.class), mock(io.ontomato.dataengine.service.authorization.DomainMemberPolicy.class));
        }

        void setObjectGrantRestrictions(String policyId, Map<Verb, String> restrictions) {
            if (restrictions == null || restrictions.isEmpty()) restrictionsByPolicy.remove(policyId);
            else restrictionsByPolicy.put(policyId, Map.copyOf(restrictions));
        }

        @Override
        public Map<Verb, String> objectGrantRestrictions(String domainId, String policyId) {
            return restrictionsByPolicy.getOrDefault(policyId, Map.of());
        }

        void setPendingCounts(Map<String, Long> counts) {
            pendingCounts = counts;
        }

        void setPolicies(String roleId, List<PolicyRef> refs) {
            rolePolicies.put(roleId, List.copyOf(refs));
        }

        @Override
        public List<PolicyRef> policies(String domainId, Set<String> roleIds) {
            List<PolicyRef> out = new ArrayList<>();
            for (String roleId : roleIds) {
                out.addAll(rolePolicies.getOrDefault(roleId, List.of()));
            }
            return out;
        }

        @Override
        public List<ObjectGrant> objectGrants(ObjectTarget target, Verb verb, Set<String> policyIds) {
            return objectGrantsForVerbs(target, Set.of(verb), policyIds);
        }

        @Override
        public List<ObjectGrant> objectGrantsForVerbs(ObjectTarget target, Set<Verb> verbs, Set<String> policyIds) {
            List<ObjectGrant> out = new ArrayList<>();
            for (String pid : policyIds) {
                for (ObjectGrant grant : objectGrants.getOrDefault(pid, Set.of())) {
                    if (grant.target().equals(target) && verbs.contains(grant.verb())) out.add(grant);
                }
            }
            return out;
        }

        @Override
        public Map<Verb, Set<String>> objectKeysByVerb(String domainId, Kind kind, Set<Verb> verbs, Set<String> policyIds) {
            throw new UnsupportedOperationException("The governance fixture does not read catalogues");
        }

        @Override
        public List<ObjectGrant> policyObjectGrants(String domainId, String policyId) {
            return List.copyOf(objectGrants.getOrDefault(policyId, Set.of()));
        }

        @Override
        public List<ObjectGrant> domainObjectGrants(String domainId) {
            return objectGrants.values().stream().flatMap(Set::stream).toList();
        }

        @Override
        public List<ObjectGrant> policyEntryGrants(String domainId, String policyId) {
            throw new UnsupportedOperationException("The governance fixture does not read ontology entry edges");
        }

        @Override
        public List<ObjectGrant> applicationEntryGrants(String domainId, String applicationId) {
            throw new UnsupportedOperationException("The governance fixture does not read ontology entry edges");
        }

        @Override
        public List<ObjectGrant> policyActionGrants(String domainId, String policyId) {
            throw new UnsupportedOperationException("The governance fixture does not read ontology action edges");
        }

        @Override
        public List<ObjectGrant> actionPolicyGrants(String domainId, String actionId) {
            throw new UnsupportedOperationException("The governance fixture does not read ontology action edges");
        }

        @Override
        public List<ObjectGrant> policyObjectGrants(String domainId, String policyId, Set<Kind> kinds) {
            throw new UnsupportedOperationException("The governance fixture does not read ontology object edges");
        }

        @Override
        public List<ObjectGrant> targetObjectGrants(String domainId, String targetId, Set<Kind> kinds) {
            throw new UnsupportedOperationException("The governance fixture does not read ontology object edges");
        }

        @Override
        public List<ObjectGrant> policyCreateGrants(String domainId, Set<String> policyIds, Set<Kind> kinds) {
            throw new UnsupportedOperationException("The governance fixture does not read ontology creation summaries");
        }

        @Override
        public Set<String> policyUseKeys(String domainId, String policyId, Kind kind, Set<String> targetIds) {
            throw new UnsupportedOperationException("The governance fixture does not read ontology domain sharing");
        }

        @Override
        public List<PolicyRef> domainRolePolicies(String domainId) {
            return rolePolicies.values().stream().flatMap(List::stream).toList();
        }

        @Override
        public Map<String, Map<String, ManagementOperations.Access>> domainManagementGroups(String domainId) {
            Map<String, Map<String, ManagementOperations.Access>> out = new LinkedHashMap<>();
            managementGroups.forEach((pid, groups) -> out.put(pid, Map.copyOf(groups)));
            return out;
        }

        @Override
        public Map<String, ManagementOperations.Access> managementGroups(String domainId, Set<String> policyIds) {
            Map<String, ManagementOperations.Access> out = new LinkedHashMap<>();
            for (String pid : policyIds) {
                managementGroups.getOrDefault(pid, Map.of())
                        .forEach((groupId, access) -> out.merge(groupId, access, ManagementOperations.Access::max));
            }
            return Map.copyOf(out);
        }

        @Override
        public Set<String> policyRoleIds(String domainId, String policyId) {
            Set<String> out = new LinkedHashSet<>();
            for (var entry : rolePolicies.entrySet()) {
                if (entry.getValue().stream().anyMatch(ref -> ref.policyId().equals(policyId))) out.add(entry.getKey());
            }
            return out;
        }

        @Override
        public Map<String, Long> countObjectGrantsByPolicy(String domainId, Set<String> policyIds) {
            Map<String, Long> counts = new LinkedHashMap<>();
            for (String pid : policyIds) {
                long cnt = objectGrants.getOrDefault(pid, Set.of()).size();
                if (cnt > 0) counts.put(pid, cnt);
            }
            return counts;
        }

        @Override
        public Map<String, Long> countManagementGroupsByPolicy(String domainId, Set<String> policyIds) {
            Map<String, Long> counts = new LinkedHashMap<>();
            for (String pid : policyIds) {
                long cnt = managementGroups.getOrDefault(pid, Map.of()).size();
                if (cnt > 0) counts.put(pid, cnt);
            }
            return counts;
        }

        @Override
        public void grantObject(ObjectGrant grant) {
            objectGrants.computeIfAbsent(grant.policyId(), k -> new LinkedHashSet<>()).add(grant);
        }

        @Override
        public void replaceObjectLevel(String policyId, ObjectTarget target, Verb level) {
            var set = objectGrants.computeIfAbsent(policyId, k -> new LinkedHashSet<>());
            set.removeIf(g -> g.target().equals(target) && g.verb() != Verb.CREATE);
            if (level != null) {
                set.add(new ObjectGrant(policyId, target, level, null));
            }
        }

        @Override
        public void revokeObject(ObjectGrant grant) {
            objectGrants.getOrDefault(grant.policyId(), Set.of()).remove(grant);
        }

        @Override
        public void grantManagementGroup(String domainId, String policyId, String groupId, ManagementOperations.Access access) {
            managementGroups.computeIfAbsent(policyId, k -> new LinkedHashMap<>()).put(groupId, access);
        }

        @Override
        public void revokeManagementGroup(String domainId, String policyId, String groupId) {
            managementGroups.getOrDefault(policyId, Map.of()).remove(groupId);
        }
    }
}
