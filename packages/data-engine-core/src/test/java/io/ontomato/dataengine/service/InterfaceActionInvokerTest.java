package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyInt;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.agent.AgentExecutionAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.test.util.ReflectionTestUtils;

class InterfaceActionInvokerTest {
  private static final String RULE = """
      {
        "classDef":[
          {"className":"A","attrs":[{"name":"id","type":"varchar","primaryKey":true}]},
          {"className":"B","attrs":[{"name":"id","type":"varchar","primaryKey":true}]}
        ],
        "interfaceDefs":[
          {"name":"ILinked","attrs":[{"name":"id","type":"varchar"}],
           "relationships":[],
           "actionDefs":[
             {"name":"ensureLinked","showName":"Ensure linked","required":true,
              "parameters":[
                {"name":"objectKey","type":"TYPE_STRING"},
                {"name":"targetId","type":"TYPE_STRING"}
              ]}
           ]}
        ],
        "interfaceImplementations":[
          {"interface":"ILinked","className":"A","attributes":{"id":"id"},
           "actions":{"ensureLinked":"act-a"}}
        ]
      }
      """;

  private final AdminService admin = mock(AdminService.class);
  private final ActionService actions = mock(ActionService.class);
  private final AgentExecutionAccess executions = mock(AgentExecutionAccess.class);
  private final UserPermissionSvc permissions = mock(UserPermissionSvc.class);
  private final BusinessConfigService configs = mock(BusinessConfigService.class);
  private final InterfaceActionInvoker invoker = new InterfaceActionInvoker();
  private final User user = mock(User.class);
  private final UserDataPermission permission = mock(UserDataPermission.class);
  private final Action action = action("act-a", "objectKey", "targetId");
  private final Map<String, Object> rule = JSON.parseObject(RULE);
  private final ActionCallerCredential callerCredential = ActionCallerCredential.ofToken("caller-token");

  @BeforeEach
  void wire() throws Exception {
    when(user.getId()).thenReturn("u1");
    when(user.getDomainId()).thenReturn("d1");
    when(admin.getJSONRule("d1")).thenReturn(rule);
    when(actions.queryById("act-a")).thenReturn(action);
    when(executions.requireMember("d1", "u1")).thenReturn(user);
    when(permissions.getDataPermission("u1", "d1")).thenReturn(permission);
    BusinessConfig config = new BusinessConfig();
    config.setDslCookerTimeout(300_000L);
    when(configs.get("d1")).thenReturn(config);
    PythonExecuteResult executed = new PythonExecuteResult();
    executed.setResult("{\"answer\":{\"objectKey\":\"created-1\"}}");
    when(actions.executeNested(eq("act-a"), any(), eq("en"), eq(user), eq(permission),
        anyInt(), any(), any(Standalone.class), any(ActionCallerCredential.class), anyList())).thenReturn(executed);

    ReflectionTestUtils.setField(invoker, "adminService", admin);
    ReflectionTestUtils.setField(invoker, "actionService", actions);
    ReflectionTestUtils.setField(invoker, "executions", executions);
    ReflectionTestUtils.setField(invoker, "permissions", permissions);
    ReflectionTestUtils.setField(invoker, "businessConfigs", configs);
  }

  @Test
  void dispatchesConcreteActionWithNullableObjectKeyAndCallerChain() throws Exception {
    JSONObject body = JSONObject.of(
        "interfaceKey", "ILinked",
        "actionKey", "ensureLinked",
        "className", "A",
        "objectKey", null,
        "arguments", JSONObject.of("targetId", "b-1"));

    var result = invoker.invoke(claims("outer"), callerCredential, body, "en");

    assertEquals("{\"answer\":{\"objectKey\":\"created-1\"}}", result.getResult());
    @SuppressWarnings("unchecked")
    ArgumentCaptor<JSONObject> params = ArgumentCaptor.forClass(JSONObject.class);
    verify(actions).executeNested(eq("act-a"), params.capture(), eq("en"), eq(user), eq(permission),
        eq(5), any(ExecutionTarget.class), any(Standalone.class), eq(callerCredential),
        eq(List.of("outer", "act-a")));
    assertTrue(params.getValue().containsKey("objectKey"));
    assertEquals(null, params.getValue().get("objectKey"));
    assertEquals("b-1", params.getValue().getString("targetId"));
  }

  @Test
  void preservesApiKeyCallerCredentialForTheNestedAction() throws Exception {
    JSONObject body = JSONObject.of(
        "interfaceKey", "ILinked", "actionKey", "ensureLinked", "className", "A",
        "objectKey", "a-1", "arguments", JSONObject.of("targetId", "b-1"));
    var apiKeyCredential = ActionCallerCredential.ofApiKey("caller-api-key");

    invoker.invoke(claims("outer"), apiKeyCredential, body, "en");

    verify(actions).executeNested(eq("act-a"), any(), eq("en"), eq(user), eq(permission),
        eq(5), any(ExecutionTarget.class), any(Standalone.class), eq(apiKeyCredential),
        eq(List.of("outer", "act-a")));
  }

  @Test
  void rejectsInterfaceActionCycleBeforeExecutingNestedAction() throws Exception {
    JSONObject body = JSONObject.of(
        "interfaceKey", "ILinked", "actionKey", "ensureLinked", "className", "A",
        "objectKey", "a-1", "arguments", JSONObject.of("targetId", "b-1"));

    OwnerRefusal refused = assertThrows(OwnerRefusal.class,
        () -> invoker.invoke(claims("outer", "act-a"), callerCredential, body, "en"));

    assertEquals("INTERFACE_ACTION_RECURSION", refused.code());
    verify(actions, never()).executeNested(any(), any(), any(), any(), any(), anyInt(), any(), any(), any(), anyList());
  }

  @Test
  void rejectsUnknownOrMissingArgumentsBeforeExecutingNestedAction() throws Exception {
    JSONObject missing = JSONObject.of(
        "interfaceKey", "ILinked", "actionKey", "ensureLinked", "className", "A",
        "objectKey", null, "arguments", JSONObject.of());
    assertEquals("INTERFACE_ACTION_ARGUMENTS_INVALID",
        assertThrows(OwnerRefusal.class, () -> invoker.invoke(
            claims("outer"), ActionCallerCredential.none(), missing, "en")).code());

    JSONObject unknown = JSONObject.of(
        "interfaceKey", "ILinked", "actionKey", "ensureLinked", "className", "A",
        "objectKey", null, "arguments", JSONObject.of("targetId", "b-1", "extra", true));
    assertEquals("INTERFACE_ACTION_ARGUMENTS_INVALID",
        assertThrows(OwnerRefusal.class, () -> invoker.invoke(
            claims("outer"), ActionCallerCredential.none(), unknown, "en")).code());

    JSONObject nestedKey = JSONObject.of(
        "interfaceKey", "ILinked", "actionKey", "ensureLinked", "className", "A",
        "objectKey", null, "arguments", JSONObject.of("objectKey", "x", "targetId", "b-1"));
    assertEquals("INTERFACE_ACTION_ARGUMENTS_INVALID",
        assertThrows(OwnerRefusal.class, () -> invoker.invoke(
            claims("outer"), ActionCallerCredential.none(), nestedKey, "en")).code());
    verify(actions, never()).executeNested(any(), any(), any(), any(), any(), anyInt(), any(), any(), any(), anyList());
  }

  @Test
  void rejectsUnpublishedActionForLiveTarget() throws Exception {
    action.setStatus(Action.STATUS_PENDING_REVIEW);
    JSONObject body = JSONObject.of(
        "interfaceKey", "ILinked", "actionKey", "ensureLinked", "className", "A",
        "objectKey", "a-1", "arguments", JSONObject.of("targetId", "b-1"));

    OwnerRefusal refused = assertThrows(OwnerRefusal.class,
        () -> invoker.invoke(claims("outer"), ActionCallerCredential.none(), body, "en"));

    assertEquals("INTERFACE_ACTION_INVALID", refused.code());
    assertTrue(refused.getMessage().contains("not published"));
  }

  private JSONObject claims(String... chain) {
    JSONObject claims = JSONObject.of(
        "domainId", "d1",
        "userId", "u1",
        "classScopeMode", "caller",
        "classNames", List.of(),
        "expiresAt", System.currentTimeMillis() + 600_000L,
        "actionExecution", JSON.toJSON(new ActionRuntimeGrant(
            "d1", "u1", chain[0], null, null, List.of(chain))));
    return claims;
  }

  private static Action action(String id, String... parameterNames) {
    var parameters = new com.alibaba.fastjson2.JSONArray();
    parameters.add(JSONObject.of("name", "objectKey", "type", "TYPE_STRING"));
    for (int i = 1; i < parameterNames.length; i++) {
      parameters.add(JSONObject.of("name", parameterNames[i], "type", "TYPE_STRING"));
    }
    Action action = new Action();
    action.setId(id);
    action.setDomainId("d1");
    action.setStatus(Action.STATUS_PUBLISHED);
    action.setApprovalMode(Action.APPROVAL_AUTO);
    var function = new io.ontomato.dataengine.bean.function.Function();
    function.setOperation(io.ontomato.dataengine.bean.function.Function.OPERATION_WRITE);
    function.setParameters(parameters.toJavaList(io.ontomato.dataengine.bean.function.Parameter.class));
    action.setFunction(function);
    return action;
  }
}
