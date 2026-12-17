package io.ontomato.dataengine.service;

import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberIdentitySnapshotLookup;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.impl.ABCProgramServiceImpl;
import io.ontomato.dataengine.service.impl.FunctionExplanations;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DBSchemaUtil;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import lombok.extern.slf4j.Slf4j;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

/** Runs a saved Action once inside an isolated business-DB sandbox and records the receipt via ActionTrialStore. */
@Slf4j
@Service
public class ActionTrialService {
  @org.springframework.beans.factory.annotation.Autowired
  private OntologyQueryService queries;

  @org.springframework.beans.factory.annotation.Autowired
  private FunctionExplanations explanations;

  private final ActionTrialStore trials;
  private final LangService messages;
  private final ActionService actions;
  private final io.ontomato.dataengine.service.authorization.ActionAuthorization authorization;
  private final DataSandboxService sandboxes;
  private final ActionPreconditionService preconditions;
  private final MemberIdentitySnapshotLookup identitySnapshots;
  private final ABCProgramService programs;

  public ActionTrialService(ActionTrialStore trials, LangService messages, ActionService actions,
      io.ontomato.dataengine.service.authorization.ActionAuthorization authorization, DataSandboxService sandboxes, ActionPreconditionService preconditions,
      MemberIdentitySnapshotLookup identitySnapshots, ABCProgramService programs) {
    this.trials = trials;
    this.messages = messages;
    this.actions = actions;
    this.authorization = authorization;
    this.sandboxes = sandboxes;
    this.preconditions = preconditions;
    this.identitySnapshots = identitySnapshots;
    this.programs = programs;
  }

  public JSONObject trialSavedAction(String actionId, JSONObject sampleInput, JSONObject parameterValues,
      String lang, User user, UserDataPermission permission, int timeoutMinutes) throws Exception {
    return trialSavedAction(actionId, sampleInput, parameterValues, lang, user, permission,
        timeoutMinutes, ActionCallerCredential.none());
  }

  public JSONObject trialSavedAction(String actionId, JSONObject sampleInput, JSONObject parameterValues,
      String lang, User user, UserDataPermission permission, int timeoutMinutes,
      ActionCallerCredential callerCredential)
      throws Exception {
    return trialSavedAction(actionId, sampleInput, parameterValues, lang, user, permission,
        timeoutMinutes, callerCredential, List.of());
  }

  public JSONObject trialSavedAction(String actionId, JSONObject sampleInput, JSONObject parameterValues,
      String lang, User user, UserDataPermission permission, int timeoutMinutes,
      ActionCallerCredential callerCredential,
      List<ActionExecutionFiles.UploadedFile> uploadedFiles)
      throws Exception {
    if (actionId == null || actionId.isBlank()) throw invalid("id: expected a nonempty action id");
    String domain = user.getDomainId();
    Action action = actions.queryById(actionId);
    if (action == null || !domain.equals(action.getDomainId()))
      throw new OwnerRefusal("ACTION_NOT_FOUND", messages.get(lang, "Action.notFound"));
    Function function = action.getFunction();
    if (function == null) throw invalid(messages.get(lang, "Action.functionMissing"));
    if (!domain.equals(function.getDomainId())) throw invalid("Function is outside the current domain");
    try {
      ActionFunctionAdmission.requireSupported(function, messages, lang);
    } catch (IllegalArgumentException error) {
      throw invalid(error.getMessage());
    }

    var subject = authorization.subject(user);
    authorization.requireEdit(subject, action);

    // Saved-action trials enforce the frozen write scope for published actions and the explained
    // write scope of the current files for unpublished drafts.
    boolean published = Action.STATUS_PUBLISHED.equals(action.getStatus());
    if (published && function.getFrozenWriteClasses() == null) {
      throw new OwnerRefusal("ACTION_NOT_EXECUTABLE", "Published action write scope is not frozen");
    }
    if (!published) explanations.ensure(function, lang);

    JSONObject sample;
    try {
      sample = sandboxes.validateSample(sampleInput == null
          ? JSONObject.of("objDatas", List.of(), "relDatas", List.of(), "vectorDatas", List.of())
          : sampleInput, Map.of(), domain);
    } catch (AgentHttpException | IllegalArgumentException error) {
      throw invalid(error.getMessage());
    }
    List<String> sampleClasses = sample.getJSONArray("objDatas").toJavaList(JSONObject.class).stream()
        .map(item -> item.getString("className")).distinct().toList();
    if (!sampleClasses.isEmpty()) {
      try {
        if (!QueryAccessService.classScope(permission, sampleClasses).containsAll(sampleClasses))
          throw forbidden("Sample includes classes outside the caller's scope");
      } catch (ResponseStatusException error) {
        throw forbidden(detail(error));
      }
    }

    JSONObject params = parameterValues == null ? new JSONObject() : new JSONObject(parameterValues);
    ActionExecutionFiles.verifyNoForgedFileParams(function, params, uploadedFiles, "ACTION_TRIAL_INVALID");
    ActionTarget target = action.getTarget();
    // A missing target key is reported as a failed trial. The other parameters still undergo binding.
    if (target != null) params.putIfAbsent(target.keyParameter(), null);
    Function bound;
    try {
      bound = MetricViewBindings.executionWriteFunction(function, params);
    } catch (IllegalArgumentException error) {
      throw invalid(error.getMessage());
    }
    String digest = trials.digest(action);
    String trialId = UUID.randomUUID().toString();
    long expiresAt = System.currentTimeMillis() + timeoutMinutes * 60000L;
    String sandboxId = null;
    try {
      try {
        sandboxId = sandboxes.open(domain, user.getId(), "action-trial:" + trialId, expiresAt, sampleClasses);
        if (sandboxId == null || sandboxId.isBlank())
          throw new IllegalStateException("Sandbox did not register an execution target");
        if (!sampleClasses.isEmpty()) {
          sandboxes.replaceClasses(sandboxId, sampleClasses, sample, domain);
          sandboxes.reset(sandboxId, domain);
        }
      } catch (RuntimeException error) {
        throw new OwnerRefusal("ACTION_TRIAL_SANDBOX_UNAVAILABLE",
            messages.get(lang, "Action.trialSandboxUnavailable") + ": " + detail(error));
      }
      var sandboxTarget = ExecutionTarget.actionTrial(sandboxId, sampleClasses, expiresAt);
      var admission = authorization.requireExecution(subject, action,
          new io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone(), sandboxTarget);
      var execution = execute(trialId, action, bound, params, lang, user, permission, timeoutMinutes,
          sandboxTarget, admission, callerCredential, uploadedFiles);
      var trial = trials.record(trialId, domain, action.getId(), digest, execution.result(), user.getId(),
          execution.errorCode(), execution.errorDetail());
      String status = trials.statusCode(trial);
      boolean passed = "passed".equals(status);
      JSONObject receipt = JSONObject.of("trialId", trial.id(), "actionId", actionId, "digest", digest,
          "status", trial.status(), "passed", passed, "result", trial.result(),
          "error", trial.error(), "spendTime", trial.spendTime(), "testedAt", trial.testedAt().toString(),
          "trialStatus", status, "trialStatusLabel", messages.get(lang, "Action.sandboxTrial." + status));
      if (!passed) {
        if (execution.errorCode() != null) receipt.put("errorCode", execution.errorCode());
        if (execution.errorParams() != null && !execution.errorParams().isEmpty()) receipt.put("errorParams", execution.errorParams());
        if (execution.errorDetail() != null && !execution.errorDetail().isBlank()) receipt.put("technicalDetail", execution.errorDetail());
        receipt.put("userMessage", userFailureMessage(trial.error(), execution.errorCode(), lang));
      } else {
        receipt.put("userMessage", messages.get(lang, "Action.sandboxTrial.passed"));
      }
      return receipt;
    } finally {
      if (sandboxId != null && !sandboxId.isBlank()) {
        try {
          sandboxes.close(sandboxId, domain);
        } catch (RuntimeException error) {
          log.error("Could not close action trial sandbox {}", sandboxId, error);
        }
      }
    }
  }

  public static final String CODE_MISSING_SAMPLE_DATA = "ACTION_TRIAL_MISSING_SAMPLE_DATA";
  public static final String CODE_EXECUTION_FAILED = "ACTION_TRIAL_EXECUTION_FAILED";
  private static final Pattern MISSING_CLASSES_PATTERN = Pattern.compile("\"missingClasses\"\\s*:\\s*(\\[[^\\]]*\\])");

  private record TrialExecution(PythonExecuteResult result, String errorCode, JSONObject errorParams, String errorDetail) {}

  private TrialExecution execute(String trialId, Action action, Function function, JSONObject params,
      String lang, User user, UserDataPermission permission, int timeoutMinutes, ExecutionTarget target,
      MemberCapabilityGrantLookup.Admission admission, ActionCallerCredential callerCredential,
      List<ActionExecutionFiles.UploadedFile> uploadedFiles) throws Exception {
    long started = System.currentTimeMillis();
    try {
      if (action.getTarget() != null) {
        String key = action.getTarget().key(params);
        String targetClass = DBSchemaUtil.normalizeClassName(action.getTarget().className(), trials.classes(user.getDomainId()));
        target.requireClasses(List.of(targetClass));
        if (!admission.unrestricted() && !queries.actionTargetExists(action.getTarget(), key, admission,
            new QueryAccessService.Access(user, permission, null, null, null)
                .withTarget(target)
                .withOriginSessionToken(io.ontomato.dataengine.util.SaTokenSession.currentInteractiveTokenFor(user.getId(), user.getDomainId()))))
          return new TrialExecution(failed(messages.get(lang, "Action.targetOutsideScope"), started), null, null, null);
      }
      var verdict = preconditions.evaluate(action, params, user, permission, target);
      if (!verdict.satisfied())
        return new TrialExecution(
            failed(messages.get(lang, "Action.preconditionFailed") + ": " + String.join("; ", verdict.violations()), started),
            null, null, null);
      var snapshot = identitySnapshots.snapshot(user, user.getDomainId());
      var grant = ActionRuntimeGrant.capture(action, user, params,
          new io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone());
      Object[] execution = programs.execute(trialId, function, user.getId(), permission, target.sandboxId(),
          lang, timeoutMinutes, user.getDomainId(),
          new ABCProgramService.ExecutionContext(null, snapshot, target, grant,
              callerCredential, uploadedFiles));
      PythonExecuteResult result = (PythonExecuteResult) execution[1];
      if (ActionTrialStore.passed(result)) {
        if (execution[0] != null)
          result.setResult(JSON.toJSONString(JSONObject.of("answer", execution[0]), JSONWriter.Feature.WriteMapNullValue));
        else if (result.getResult() == null || result.getResult().isBlank()) result.setResult("{\"completed\":true}");
        return new TrialExecution(result, null, null, null);
      }
      String rawError = result.getError();
      if (isSandboxMissingDataError(rawError, target)) {
        List<String> missing = extractMissingClasses(rawError);
        if (missing.isEmpty()) missing = expectedMissingClasses(action, target);
        return missingSampleFailure(missing, rawError, lang, result.getSpendTime() == null ? System.currentTimeMillis() - started : result.getSpendTime());
      }
      return new TrialExecution(result, null, null, rawError);
    } catch (SandboxException sandbox) {
      if ("SANDBOX_FORBIDDEN".equals(sandbox.getCode())) {
        List<String> missing = sandbox.missingClasses().isEmpty()
            ? expectedMissingClasses(action, target) : sandbox.missingClasses();
        String technical = detail(sandbox)
            + (missing.isEmpty() ? "" : " (missing classes: " + String.join(", ", missing) + ")");
        return missingSampleFailure(missing, technical, lang, System.currentTimeMillis() - started);
      }
      String raw = detail(sandbox);
      return new TrialExecution(failed(raw, started), null, null, raw);
    } catch (ResponseStatusException | IllegalArgumentException | ServiceException error) {
      String raw = detail(error);
      return new TrialExecution(failed(raw, started), null, null, raw);
    }
  }

  private TrialExecution missingSampleFailure(List<String> missingClasses, String technicalDetail, String lang, long spendMs) {
    String message;
    JSONObject params = null;
    if (!missingClasses.isEmpty()) {
      String separator = lang != null && lang.toLowerCase(Locale.ROOT).startsWith("zh") ? "、" : ", ";
      String joined = String.join(separator, missingClasses);
      String template = messages.get(lang, "Action.trialMissingSampleData");
      message = template != null && template.contains("{0}")
          ? template.replace("{0}", joined)
          : (template == null || template.isBlank() ? "Action.trialMissingSampleData" : template) + ": " + joined;
      params = JSONObject.of("classNames", joined);
    } else {
      message = messages.get(lang, "Action.trialMissingSampleDataGeneric");
    }
    var result = new PythonExecuteResult();
    result.setError(message);
    result.setSpendTime(spendMs);
    return new TrialExecution(result, CODE_MISSING_SAMPLE_DATA, params, technicalDetail);
  }

  private String userFailureMessage(String error, String errorCode, String lang) {
    if (CODE_MISSING_SAMPLE_DATA.equals(errorCode)) return error;
    if (error != null) {
      String preconditionPrefix = messages.get(lang, "Action.preconditionFailed");
      String targetOutsideScope = messages.get(lang, "Action.targetOutsideScope");
      if ((preconditionPrefix != null && error.startsWith(preconditionPrefix))
          || (targetOutsideScope != null && error.equals(targetOutsideScope))) {
        return error;
      }
    }
    return messages.get(lang, "panels.action.trial.executionFailed");
  }

  private static boolean isSandboxMissingDataError(String rawError, ExecutionTarget target) {
    if (rawError == null || rawError.isBlank()) return false;
    if (rawError.contains("SANDBOX_FORBIDDEN")) return true;
    return target.classNames().isEmpty()
        && (rawError.contains("Query grant rejected") || rawError.contains("403"));
  }

  private static List<String> extractMissingClasses(String rawError) {
    if (rawError == null || rawError.isBlank()) return List.of();
    Matcher matcher = MISSING_CLASSES_PATTERN.matcher(rawError);
    if (!matcher.find()) return List.of();
    try {
      var array = JSON.parseArray(matcher.group(1));
      if (array == null) return List.of();
      return array.toJavaList(String.class).stream()
          .filter(name -> name != null && !name.isBlank()).distinct().toList();
    } catch (RuntimeException ignored) {
      return List.of();
    }
  }

  private List<String> expectedMissingClasses(Action action, ExecutionTarget target) {
    var candidates = new LinkedHashSet<String>();
    var classDefs = trials.classes(action.getDomainId());
    if (action.getTarget() != null && action.getTarget().className() != null) {
      candidates.add(DBSchemaUtil.normalizeClassName(action.getTarget().className(), classDefs));
    }
    for (String writeClass : ABCProgramServiceImpl.writeClassScope(action)) {
      if (writeClass != null && !writeClass.isBlank()) {
        candidates.add(DBSchemaUtil.normalizeClassName(writeClass, classDefs));
      }
    }
    if (action.getDefinition() != null) {
      var reads = action.getDefinition().getJSONArray("reads");
      if (reads != null) {
        for (int i = 0; i < reads.size(); i++) {
          var item = reads.getJSONObject(i);
          if (item == null) continue;
          String className = item.getString("className");
          if (className == null || className.isBlank()) className = item.getString("class");
          if (className != null && !className.isBlank()) {
            candidates.add(DBSchemaUtil.normalizeClassName(className, classDefs));
          }
        }
      }
    }
    return target.missingClasses(List.copyOf(candidates));
  }

  private static String detail(RuntimeException error) {
    if (error instanceof ResponseStatusException response && response.getReason() != null && !response.getReason().isBlank())
      return response.getReason();
    String message = error.getMessage();
    return message == null || message.isBlank() ? error.getClass().getSimpleName() : message;
  }

  private static PythonExecuteResult failed(String message, long started) {
    var result = new PythonExecuteResult();
    result.setError(message);
    result.setSpendTime(System.currentTimeMillis() - started);
    return result;
  }

  private static OwnerRefusal invalid(String message) {
    return new OwnerRefusal("ACTION_TRIAL_INVALID", message);
  }

  private static OwnerRefusal forbidden(String message) {
    return new OwnerRefusal("ACTION_TRIAL_FORBIDDEN", message);
  }
}
