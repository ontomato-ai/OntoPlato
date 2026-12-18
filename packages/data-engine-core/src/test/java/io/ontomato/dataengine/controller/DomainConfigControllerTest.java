package io.ontomato.dataengine.controller;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.times;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import cn.dev33.satoken.stp.StpUtil;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysDomainMembership;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.agent.AgentRuntimeClient;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.sys.impl.DomainConfigImportService;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.vector.VectorRebuildService;
import io.ontomato.dataengine.service.vector.VectorRebuildStatus;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.support.TransactionTemplate;

class DomainConfigControllerTest {
    private final JdbcTemplate jdbc = mock(JdbcTemplate.class);
    private final TransactionTemplate transactions = mock(TransactionTemplate.class);
    private final VectorRebuildService vectors = mock(VectorRebuildService.class);
    private final AgentRuntimeClient runtime = mock(AgentRuntimeClient.class);
    private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
    private final DomainMembershipSvc memberships = mock(DomainMembershipSvc.class);
    private final ObjectMapper json = new ObjectMapper();
    private final io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore grantStore =
            mock(io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore.class);
    private final AuthorizationPolicies policyOwner = new AuthorizationPolicies(
            grantStore,
            new ManagementOperations(List.of(new AuditLogController.Operations(), new MaintenanceController.Operations(),
                    () -> List.of(
                            new ManagementOperations.Operation("skills.library.read", "Read skills", ManagementOperations.Access.READ),
                            new ManagementOperations.Operation("skills.library.change", "Change skills", ManagementOperations.Access.CHANGE)))),
            null, null, null);
    private final DomainConfigImportService imports = new DomainConfigImportService(
            jdbc, transactions, json, null, null, null, vectors, null, policyOwner,
            null, null, null, null, null, null, null, null, null, runtime, mock(io.ontomato.dataengine.productstorage.MarketInstallationStore.class));
    private final MockMvc mvc = MockMvcBuilders
            .standaloneSetup(new DomainConfigController(identity, memberships, imports))
            .setMessageConverters(new MappingJackson2HttpMessageConverter(json)).build();

    @Test
    void onlyTheAuthenticatedDomainsBuiltInAdministratorCanUseTheEndpoints() throws Exception {
        mvc.perform(get("/domain-config/metadata")).andExpect(status().isUnauthorized());
        mvc.perform(get("/domain-config/snapshot").param("kind", "release")).andExpect(status().isUnauthorized());
        var ordinary = actor("member", "target");
        when(identity.getCurrentUser()).thenReturn(ordinary);
        when(memberships.get("member", "target")).thenReturn(SysDomainMembership.builder().isAdmin(0).build());
        mvc.perform(get("/domain-config/metadata").header("tk", "ordinary-login")).andExpect(status().isForbidden());
        mvc.perform(get("/domain-config/snapshot").param("kind", "backup")).andExpect(status().isForbidden());
        for (String endpoint : new String[]{"preflight", "import"}) {
            mvc.perform(post("/domain-config/" + endpoint).header("X-API-Key", "ordinary-key")
                    .contentType(MediaType.APPLICATION_JSON).content("{\"targetDomainId\":\"target\"}"))
                    .andExpect(status().isForbidden());
        }
        var systemAdministrator = actor(SystemUtils.SUPER_ADMIN, null);
        when(identity.getCurrentUser()).thenReturn(systemAdministrator);
        mvc.perform(get("/domain-config/metadata")).andExpect(status().isForbidden());
        administrator();
        mvc.perform(get("/domain-config/metadata")).andExpect(status().isOk())
                .andExpect(jsonPath("$.data.domainId").value("target"));
        for (String endpoint : new String[]{"preflight", "import"}) {
            mvc.perform(post("/domain-config/" + endpoint).contentType(MediaType.APPLICATION_JSON)
                    .content("{\"targetDomainId\":\"another-domain\"}")).andExpect(status().isForbidden());
        }
        verifyNoInteractions(jdbc);
    }

    @Test
    void bothEntryPointsReject419BeforeReadingTheSnapshotOrWriting() throws Exception {
        administrator();
        mvc.perform(post("/domain-config/preflight/version").contentType(MediaType.APPLICATION_JSON).content("""
                {"targetDomainId":"target","bundle":{"format":"ontomato-domain-config","formatVersion":1,
                  "service":"https://old-service.example"}}
                """)).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.message").value("不支持导入 4.1.9 导出的配置包。请先升级到 5.0，再重新导出。"));
        try (var sa = mockStatic(StpUtil.class)) {
            sa.when(StpUtil::getTokenValue).thenReturn("session");
            for (String endpoint : new String[]{"preflight", "import"}) {
                mvc.perform(post("/domain-config/" + endpoint).contentType(MediaType.APPLICATION_JSON).content("""
                        {"targetDomainId":"target","bundle":{"format":"ontomato-domain-config","formatVersion":1,
                          "compatibilityBaseline":"4.1.1"}}
                        """)).andExpect(status().isBadRequest())
                        .andExpect(jsonPath("$.message").value("不支持导入 4.1.9 导出的配置包。请先升级到 5.0，再重新导出。"));
                mvc.perform(post("/domain-config/" + endpoint).contentType(MediaType.APPLICATION_JSON)
                        .header(HttpHeaders.ACCEPT_LANGUAGE, "en")
                        .locale(java.util.Locale.ENGLISH).content("""
                        {"targetDomainId":"target","bundle":{"format":"ontomato-domain-config","formatVersion":2,
                          "sourceProductVersion":"v4.1.9-rc.1+build"}}
                        """)).andExpect(status().isBadRequest())
                        .andExpect(jsonPath("$.message").value("Configuration packages from 4.1.9 cannot be imported. Upgrade to 5.0 and export again."));
                mvc.perform(post("/domain-config/" + endpoint).contentType(MediaType.APPLICATION_JSON).content("""
                        {"targetDomainId":"target","bundle":{"format":"ontomato-domain-config","formatVersion":2,
                          "domain":{"id":"target"},"kind":"backup","tables":{}}}
                        """)).andExpect(status().isBadRequest())
                        .andExpect(jsonPath("$.message").value("不支持导入 v2 配置包，请用新版重新导出。"));
            }
        }
        verifyNoInteractions(jdbc);
    }

    @Test
    void preflightRejectsRemovedCreateGrants() throws Exception {
        administrator();
        var request = releaseRequest();
        var tables = (ObjectNode) request.path("bundle").path("tables");
        tables.withArray("sys_post").addObject().put("id", "policy").put("domain_id", "source").put("post_type", 3);
        for (String kind : List.of("ACTION", "READ_FUNCTION", "METRIC")) {
            tables.withArray("object_policy_grant").addObject().put("domain_id", "source").put("policy_id", "policy")
                    .put("target_kind", kind).put("target_key", "").put("verb", "CREATE").putNull("scope");
        }
        try (var sa = mockStatic(StpUtil.class)) {
            sa.when(StpUtil::getTokenValue).thenReturn("session");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest());
        }
        verifyNoInteractions(transactions, jdbc);
    }

    @Test
    void preflightAndImportRejectWrongFunctionDirectionBeforeWriting() throws Exception {
        administrator();
        var request = releaseRequest();
        var tables = (ObjectNode) request.path("bundle").path("tables");
        tables.withArray("sys_post").addObject().put("id", "policy").put("domain_id", "source").put("post_type", 3);
        var grant = tables.withArray("object_policy_grant").addObject().put("domain_id", "source")
                .put("policy_id", "policy").put("target_key", "function-id").putNull("scope");
        var function = tables.withArray("function").addObject().put("id", "function-id").put("domain_id", "source");
        try (var sa = mockStatic(StpUtil.class)) {
            sa.when(StpUtil::getTokenValue).thenReturn("session");
            function.put("operation", "READ");
            grant.put("target_kind", "WRITE_FUNCTION").put("verb", "EDIT");
            for (String entrypoint : List.of("preflight", "import")) {
                mvc.perform(post("/domain-config/" + entrypoint).contentType(MediaType.APPLICATION_JSON)
                        .content(request.toString())).andExpect(status().isBadRequest())
                        .andExpect(jsonPath("$.message").value("object_policy_grant row 1: no matching package definition for WRITE_FUNCTION, key function-id"));
            }
            function.put("operation", "WRITE");
            grant.put("target_kind", "READ_FUNCTION").put("verb", "USE");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value("object_policy_grant row 1: no matching package definition for READ_FUNCTION, key function-id"));
        }
        verifyNoInteractions(transactions);
    }

    @Test
    void privateApplicationWildcardCanBeRestoredOnlyInTheOriginalDomain() throws Exception {
        administrator();
        var request = releaseRequest();
        var bundle = (ObjectNode) request.path("bundle");
        var tables = (ObjectNode) bundle.path("tables");
        var policy = tables.withArray("sys_post").addObject().put("id", "policy").put("domain_id", "source").put("post_type", 3);
        var grant = tables.withArray("object_policy_grant").addObject().put("domain_id", "source")
                .put("policy_id", "policy").put("target_kind", "ENTRY").put("target_key", "app-private/*")
                .put("verb", "ENTER").putNull("scope");
        var target = new io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget("target",
                io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind.APPLICATION, "app-private");
        when(grantStore.registeredTarget(target)).thenReturn(true);
        when(jdbc.queryForObject(org.mockito.ArgumentMatchers.contains("FROM sys_application WHERE domain_id IS NULL"), eq(Boolean.class), eq("app-private")))
                .thenReturn(false);
        try (var sa = mockStatic(StpUtil.class)) {
            sa.when(StpUtil::getTokenValue).thenReturn("session");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest());

            grant.put("target_key", "*");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isOk());

            bundle.put("kind", "backup");
            ((ObjectNode) bundle.path("domain")).put("id", "target");
            ((ObjectNode) tables.path("sys_role").path(0)).put("domain_id", "target");
            policy.put("domain_id", "target");
            grant.put("domain_id", "target").put("target_key", "app-private/*");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isOk());
        }
    }

    @Test
    void preflightRejectsMissingEmbeddingForVectorRowsBeforeJdbc() throws Exception {
        administrator();
        var request = releaseRequest();
        var tables = (ObjectNode) request.path("bundle").path("tables");
        tables.withArray("knowledgeindex").addObject().put("knowledge_id", "knowledge").put("domain_id", "source");
        try (var sa = mockStatic(StpUtil.class)) {
            sa.when(StpUtil::getTokenValue).thenReturn("session");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value("Source and target Embedding URL, model and dimensions differ. Align them before importing."));
        }
        verifyNoInteractions(transactions, jdbc);
    }

    @Test
    void preflightLocatesUnknownEntityColumnsAndKeepsTheRetainedTargetBranch() throws Exception {
        administrator();
        var request = releaseRequest();
        var bundle = (ObjectNode) request.path("bundle");
        var tables = (ObjectNode) bundle.path("tables");
        tables.withArray("sys_post").addObject().put("id", "policy").put("domain_id", "source").put("post_type", 3);
        var grant = tables.withArray("object_policy_grant").addObject().put("domain_id", "source").put("policy_id", "policy")
                .put("target_kind", "METRIC").put("target_key", "removed-metric").put("verb", "USE").putNull("scope");
        try (var sa = mockStatic(StpUtil.class)) {
            sa.when(StpUtil::getTokenValue).thenReturn("session");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value("object_policy_grant row 1: no matching package definition for METRIC, key removed-metric"));
            grant.put("retained_asset_target", true);
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value("object_policy_grant row 1: retained_asset_target is only allowed as true in a same-domain backup"));
            bundle.put("kind", "backup");
            ((ObjectNode) bundle.path("domain")).put("id", "target");
            ((ObjectNode) tables.path("sys_role").path(0)).put("domain_id", "target");
            ((ObjectNode) tables.path("sys_post").path(0)).put("domain_id", "target");
            grant.put("domain_id", "target");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isOk());
            grant.put("target_kind", "ACTION").put("target_key", "system-action").put("verb", "EXECUTE")
                    .set("scope", json.createObjectNode().put("kind", "all"));
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isOk());
            grant.put("target_kind", "ENTRY").put("target_key", "episteme/episteme").put("verb", "ENTER").putNull("scope");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value("object_policy_grant row 1: invalid retained asset target ENTRY/episteme/episteme"));
            grant.put("target_kind", "METRIC").put("target_key", "removed-metric").put("verb", "USE").putNull("scope");
            var functions = tables.withArray("function");
            functions.addObject().put("id", "package-function").put("domain_id", "target").put("operation", "READ");
            grant.put("target_kind", "READ_FUNCTION").put("target_key", "package-function");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value(
                            "object_policy_grant row 1: retained_asset_target refers to a definition already in the package: READ_FUNCTION/package-function"));
            functions.removeAll();
            grant.put("target_kind", "METRIC").put("target_key", "removed-metric");
            tables.withArray("sys_org_unit").addObject().put("id", "root").put("domain_id", "target");
            tables.withArray("sys_org_unit").addObject().put("id", "child").put("domain_id", "target").put("unknown", "value");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value("sys_org_unit row 2: unknown column unknown"));
        }
        verify(transactions, times(2)).executeWithoutResult(any());
        verifyNoInteractions(jdbc);
    }

    @Test
    void releaseSnapshotRequiresReadySourceVectors() throws Exception {
        administrator();
        when(jdbc.queryForObject(anyString(), eq(String.class), eq("target"))).thenReturn("""
                {"format":"ontomato-domain-config","formatVersion":4,"kind":"release",
                  "tables":{"metric_view_binding":[{"id":"preset"}]}}
                """);
        when(runtime.json(eq("target"), anyString(), eq("/v1/egress/policy"), eq("GET"), eq(null), eq(null)))
                .thenReturn(com.alibaba.fastjson2.JSONObject.parseObject("""
                        {"domain":{"defaultAction":"ask","rules":[{"domain":"api.example.com","action":"allow"}]}}
                        """));
        var vectorStatus = new VectorRebuildStatus();
        vectorStatus.setState(VectorRebuildStatus.State.RUNNING);
        when(vectors.status("target")).thenReturn(vectorStatus);
        mvc.perform(get("/domain-config/snapshot").param("kind", "release")).andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.message").value("Source vectors are not ready; finish the vector rebuild before exporting a release"));
        vectorStatus.setState(VectorRebuildStatus.State.READY);
        mvc.perform(get("/domain-config/snapshot").param("kind", "release")).andExpect(status().isOk())
                .andExpect(jsonPath("$.data.formatVersion").value(4))
                .andExpect(jsonPath("$.data.sandboxEgressPolicy.rules[0].domain").value("api.example.com"));
    }

    @Test
    void preflightValidatesSandboxEgressPolicyThroughRuntime() throws Exception {
        administrator();
        var request = releaseRequest();
        var bundle = (ObjectNode) request.path("bundle");
        bundle.putObject("sandboxEgressPolicy").put("defaultAction", "ask")
                .putArray("rules").addObject().put("domain", "*").put("action", "allow");
        when(runtime.json(eq("target"), eq("domain-config-validate"), eq("/v1/egress/policy/validate"), eq("POST"), any(), eq(null)))
                .thenThrow(new AgentHttpException(400, "INVALID_EGRESS_POLICY", "rules.0.domain: wildcard invalid"));
        try (var sa = mockStatic(StpUtil.class)) {
            sa.when(StpUtil::getTokenValue).thenReturn("session");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value("sandboxEgressPolicy: rules.0.domain: wildcard invalid"));
        }
        verifyNoInteractions(transactions, jdbc);
    }

    @Test
    void preflightRejectsExplicitNullSandboxEgressPolicy() throws Exception {
        administrator();
        var request = releaseRequest();
        ((ObjectNode) request.path("bundle")).putNull("sandboxEgressPolicy");
        try (var sa = mockStatic(StpUtil.class)) {
            sa.when(StpUtil::getTokenValue).thenReturn("session");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value("Invalid sandboxEgressPolicy"));
        }
        verifyNoInteractions(transactions, jdbc, runtime);
    }

    @Test
    void releaseSnapshotEnrichesExcludedGrantReasonsByLocale() throws Exception {
        administrator();
        when(jdbc.queryForObject(anyString(), eq(String.class), eq("target"))).thenReturn("""
                {"format":"ontomato-domain-config","formatVersion":4,"kind":"release",
                  "tables":{"action":[],"metric_view":[],"metric_view_binding":[],"knowledgeindex":[]},
                  "excluded":{"metric_view":0,"function":0,"product_function":0,"object_policy_grant":20,
                    "object_policy_grant_details":[{"reasonCode":"non_migrated_object_type","count":20,"kinds":{"AGENT":20}}]}}
                """);
        when(runtime.json(eq("target"), anyString(), eq("/v1/egress/policy"), eq("GET"), eq(null), eq(null)))
                .thenReturn(com.alibaba.fastjson2.JSONObject.parseObject("{\"domain\":{\"defaultAction\":\"ask\",\"rules\":[]}}"));
        mvc.perform(get("/domain-config/snapshot").param("kind", "release"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.excluded.object_policy_grant").value(20))
                .andExpect(jsonPath("$.data.excluded.object_policy_grant_details[0].reasonCode").value("non_migrated_object_type"))
                .andExpect(jsonPath("$.data.excluded.object_policy_grant_details[0].reason")
                        .value("跳过 20 条指向不随域配置迁移的对象实例的授权（AGENT: 20），这些对象留在各自域内、不在配置包中。"))
                .andExpect(jsonPath("$.data.excluded.reason")
                        .value("跳过 20 条指向不随域配置迁移的对象实例的授权（AGENT: 20），这些对象留在各自域内、不在配置包中。"));

        mvc.perform(get("/domain-config/snapshot").param("kind", "release")
                        .header(HttpHeaders.ACCEPT_LANGUAGE, "en-US"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.data.excluded.object_policy_grant_details[0].reason")
                        .value("Skipped 20 object grant(s) referencing non-migrated domain-scoped objects (AGENT: 20); those objects stay in their own domains and are not included in the package."))
                .andExpect(jsonPath("$.data.excluded.reason")
                        .value("Skipped 20 object grant(s) referencing non-migrated domain-scoped objects (AGENT: 20); those objects stay in their own domains and are not included in the package."));
    }

    @Test
    void preflightRejectsLegacyManagementPolicyOperationPackagesInSupportedLocales() throws Exception {
        administrator();
        var request = releaseRequest();
        ((ObjectNode) request.path("bundle")).put("formatVersion", 4);
        var tables = (ObjectNode) request.path("bundle").path("tables");
        tables.remove("management_policy_group");
        tables.putArray("management_policy_operation");
        try (var sa = mockStatic(StpUtil.class)) {
            sa.when(StpUtil::getTokenValue).thenReturn("session");
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value("配置包来自旧版本，接口权限格式已变更，请在新版本重新导出。"));
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .header(HttpHeaders.ACCEPT_LANGUAGE, "en")
                    .locale(java.util.Locale.ENGLISH)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value(
                            "This configuration package is from an older version whose interface permission format has changed. Export it again from the new version."));
            mvc.perform(post("/domain-config/preflight").contentType(MediaType.APPLICATION_JSON)
                    .header(HttpHeaders.ACCEPT_LANGUAGE, "ja")
                    .locale(java.util.Locale.JAPANESE)
                    .content(request.toString())).andExpect(status().isBadRequest())
                    .andExpect(jsonPath("$.message").value(
                            "この構成パッケージは旧バージョンのものであり、インターフェース権限の形式が変更されています。新バージョンから再度エクスポートしてください。"));
        }
        verifyNoInteractions(transactions, jdbc);
    }

    private ObjectNode releaseRequest() {
        var request = json.createObjectNode().put("targetDomainId", "target");
        var bundle = request.putObject("bundle").put("format", "ontomato-domain-config")
                .put("formatVersion", 5).put("kind", "release").put("sourceProductVersion", "5.0.0");
        bundle.putObject("domain").put("id", "source");
        bundle.putArray("users").addObject().put("id", "source-admin").put("loginCode", "source-admin").put("isAdmin", 1);
        var tables = bundle.putObject("tables");
        for (String table : List.of("json_rule", "function", "action", "metric_view", "metric_view_binding", "knowledgeindex", "sys_post",
                "sys_role", "sys_org_unit", "sys_org_membership", "sys_org_position", "sys_org_position_assignment",
                "sys_org_role_grant", "sys_org_grant_scope", "sys_user_permission_attr", "sys_permission_attr_source", "sys_data_permission",
                "management_policy_operation", "object_policy_grant", "sys_role_post_rlt", "sys_role_user_rlt", "domain_rail_default")) {
            tables.putArray(table);
        }
        request.set("expectedTables", tables.deepCopy());
        tables.withArray("sys_role").addObject().put("id", "admin-role").put("domain_id", "source").put("role_type", 1);
        return request;
    }

    private void administrator() {
        var administrator = actor("admin", "target");
        when(identity.getCurrentUser()).thenReturn(administrator);
        when(memberships.get("admin", "target")).thenReturn(SysDomainMembership.builder().isAdmin(1).build());
    }

    private static User actor(String id, String domain) {
        User user = mock(User.class);
        when(user.isEnable()).thenReturn(true);
        when(user.getId()).thenReturn(id);
        when(user.getDomainId()).thenReturn(domain);
        return user;
    }
}
