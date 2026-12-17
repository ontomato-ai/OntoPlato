package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.agent.AgentExecutionAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ActionPath;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

/**
 * Resolves and runs the concrete Action behind an Interface action contract.
 *
 * <p>The nested execution goes through {@link ActionService#executeNested} so publication,
 * permissions, preconditions, write scope, sandbox target and audit stay owned by Action
 * execution instead of being reimplemented here.</p>
 */
@Service
public class InterfaceActionInvoker {
  public static final int MAX_CALL_DEPTH = 8;

  @Autowired private AdminService adminService;
  @Autowired private ActionService actionService;
  @Autowired private AgentExecutionAccess executions;
  @Autowired private UserPermissionSvc permissions;
  @Autowired private BusinessConfigService businessConfigs;

  public PythonExecuteResult invoke(JSONObject claims, ActionCallerCredential callerCredential,
      JSONObject body, String lang)
      throws Exception {
    if (claims == null) throw refused("CALL_INTERFACE_GRANT_REQUIRED", "A scoped Action grant is required.");
    JSONObject actionClaims = claims.getJSONObject("actionExecution");
    if (actionClaims == null) {
      throw refused("CALL_INTERFACE_CONTEXT_REQUIRED", "callInterface can only run inside an Action.");
    }
    String domain = claims.getString("domainId");
    String actor = claims.getString("userId");
    User user = claims.getString("executionUserId") != null
        ? executions.require(domain, actor) : executions.requireMember(domain, actor);
    UserDataPermission permission = permissions.getDataPermission(actor, domain);
    ExecutionTarget target = QueryGrantService.target(claims);
    ActionRuntimeGrant current = actionClaims.toJavaObject(ActionRuntimeGrant.class);
    if (current == null || current.actionId() == null) {
      throw refused("CALL_INTERFACE_CONTEXT_REQUIRED", "callInterface requires an active Action execution.");
    }

    String interfaceKey = requiredText(body, "interfaceKey");
    String actionKey = requiredText(body, "actionKey");
    String className = requiredText(body, "className");
    Map<String, Object> rule = adminService.getJSONRule(domain);
    Map<String, Object> definition = OntologyInterfaceRegistry.definition(rule, interfaceKey);
    if (definition == null) {
      throw refused("INTERFACE_NOT_FOUND", "Unknown Interface: " + interfaceKey);
    }
    Map<String, Object> actionDef = OntologyInterfaceRegistry.actionDef(definition, actionKey);
    if (actionDef == null) {
      throw refused("INTERFACE_ACTION_NOT_FOUND",
          "Unknown Interface action: " + interfaceKey + "." + actionKey);
    }
    Map<String, Object> implementation = OntologyInterfaceRegistry.implementation(rule, interfaceKey, className);
    if (implementation == null) {
      throw refused("INTERFACE_IMPLEMENTATION_NOT_FOUND",
          "Class does not implement Interface " + interfaceKey + ": " + className);
    }
    String actionId = OntologyInterfaceRegistry.actionMapping(implementation, actionKey);
    if (actionId == null) {
      throw refused("INTERFACE_ACTION_NOT_MAPPED",
          "Interface action is not mapped for " + interfaceKey + "." + actionKey + " <- " + className);
    }
    Action action = actionService.queryById(actionId);
    String refusal = actionRefusal(action, actionDef, domain, target);
    if (refusal != null) throw refused("INTERFACE_ACTION_INVALID", refusal);

    List<String> chain = current.callChain().isEmpty()
        ? List.of(current.actionId())
        : new ArrayList<>(current.callChain());
    if (chain.size() >= MAX_CALL_DEPTH) {
      throw refused("INTERFACE_ACTION_DEPTH",
          "Interface Action call depth exceeds " + MAX_CALL_DEPTH + ".");
    }
    if (chain.contains(action.getId())) {
      throw refused("INTERFACE_ACTION_RECURSION",
          "Interface Action call cycle detected: " + String.join(" -> ", chain) + " -> " + action.getId());
    }
    List<String> nextChain = new ArrayList<>(chain);
    nextChain.add(action.getId());

    JSONObject parameters = parameters(body, actionDef, action.getFunction());
    long configuredTimeout = businessConfigs.get(domain).getDslCookerTimeout();
    int timeoutMinutes = Math.max(1, (int) (configuredTimeout / 60000L));
    ActionPath path = new Standalone();
    PythonExecuteResult result = actionService.executeNested(action.getId(), parameters, lang, user,
        permission, timeoutMinutes, target, path, callerCredential, nextChain);
    if (result != null && result.getError() != null && !result.getError().isBlank()) {
      throw new IllegalStateException(result.getError());
    }
    return result;
  }

  private static JSONObject parameters(
      JSONObject body, Map<String, Object> actionDef, Function function) {
    Object rawArguments = body.get("arguments");
    if (rawArguments != null && !(rawArguments instanceof Map<?, ?>)) {
      throw refused("INTERFACE_ACTION_ARGUMENTS_INVALID", "arguments: expected an object.");
    }
    JSONObject arguments = rawArguments == null ? new JSONObject() : new JSONObject((Map<?, ?>) rawArguments);
    if (arguments.containsKey("objectKey")) {
      throw refused("INTERFACE_ACTION_ARGUMENTS_INVALID",
          "objectKey must be supplied as its own field, not inside arguments.");
    }
    Object rawKey = body.get("objectKey");
    if (rawKey != null && !(rawKey instanceof String)) {
      throw refused("INTERFACE_ACTION_ARGUMENTS_INVALID", "objectKey: expected a string or null.");
    }
    String objectKey = (String) rawKey;
    if (objectKey != null && objectKey.isBlank()) objectKey = null;

    List<Map<String, Object>> expected = OntologyInterfaceRegistry.actionParameters(actionDef);
    List<Parameter> actual = function.getParameters() == null ? List.of() : function.getParameters();
    if (expected.isEmpty() || actual.size() != expected.size()) {
      throw refused("INTERFACE_ACTION_INVALID", "Interface action parameters do not match the mapped Action.");
    }
    for (int i = 0; i < expected.size(); i++) {
      Parameter parameter = actual.get(i);
      Map<String, Object> contract = expected.get(i);
      if (parameter == null
          || !Objects.equals(Objects.toString(contract.get("name"), "").trim(), parameter.getName())
          || !Objects.equals(Objects.toString(contract.get("type"), "").trim(), parameter.getType())) {
        throw refused("INTERFACE_ACTION_INVALID", "Interface action parameters do not match the mapped Action.");
      }
    }
    if (!"objectKey".equals(actual.getFirst().getName())
        || !Parameter.TYPE_STRING.equals(actual.getFirst().getType())) {
      throw refused("INTERFACE_ACTION_INVALID", "Interface action first parameter must be objectKey (string).");
    }

    Set<String> expectedArguments = new HashSet<>();
    JSONObject parameters = new JSONObject();
    parameters.put("objectKey", objectKey);
    for (int i = 1; i < expected.size(); i++) {
      Map<String, Object> contract = expected.get(i);
      String name = Objects.toString(contract.get("name"), "").trim();
      String type = Objects.toString(contract.get("type"), "").trim();
      expectedArguments.add(name);
      if (!arguments.containsKey(name)) {
        throw refused("INTERFACE_ACTION_ARGUMENTS_INVALID", "Missing argument: " + name);
      }
      Object value = arguments.get(name);
      if (value != null && !MetricViewBindings.accepts(type, value)) {
        throw refused("INTERFACE_ACTION_ARGUMENTS_INVALID",
            "Argument '" + name + "' requires " + type + ".");
      }
      parameters.put(name, value);
    }
    for (String supplied : arguments.keySet()) {
      if (!expectedArguments.contains(supplied)) {
        throw refused("INTERFACE_ACTION_ARGUMENTS_INVALID", "Unknown argument: " + supplied);
      }
    }
    return parameters;
  }

  private static String actionRefusal(
      Action action, Map<String, Object> actionDef, String domainId, ExecutionTarget target) {
    if (action == null || action.getFunction() == null) return "Mapped Action does not exist.";
    if (!domainId.equals(action.getDomainId())) return "Mapped Action belongs to another domain.";
    Function function = action.getFunction();
    if (!Function.OPERATION_WRITE.equals(function.getOperation())) {
      return "Interface actions must map to write Actions.";
    }
    if (Action.APPROVAL_HUMAN.equals(action.getApprovalMode())
        || Action.APPROVAL_TWO_KEYS.equals(action.getApprovalMode())) {
      return "Interface actions cannot call Actions that require human approval.";
    }
    if (Parameter.hasFileParameter(function.getParameters())) {
      return "Interface actions do not support TYPE_FILE parameters.";
    }
    if (!target.testing() && !Action.STATUS_PUBLISHED.equals(action.getStatus())) {
      return "Mapped Action is not published.";
    }
    List<Parameter> actual = function.getParameters() == null ? List.of() : function.getParameters();
    List<Map<String, Object>> expected = OntologyInterfaceRegistry.actionParameters(actionDef);
    if (actual.size() != expected.size()) {
      return "Interface action parameters do not match the mapped Action.";
    }
    for (int i = 0; i < expected.size(); i++) {
      Parameter parameter = actual.get(i);
      Map<String, Object> contract = expected.get(i);
      if (parameter == null
          || !Objects.equals(Objects.toString(contract.get("name"), "").trim(), parameter.getName())
          || !Objects.equals(Objects.toString(contract.get("type"), "").trim(), parameter.getType())) {
        return "Interface action parameters do not match the mapped Action.";
      }
    }
    return null;
  }

  private static String requiredText(JSONObject body, String field) {
    Object value = body.get(field);
    if (!(value instanceof String text) || text.isBlank()) {
      throw refused("INTERFACE_ACTION_ARGUMENTS_INVALID", field + ": expected a nonempty string.");
    }
    return text.trim();
  }

  private static OwnerRefusal refused(String code, String message) {
    return new OwnerRefusal(code, message);
  }
}
