package io.ontomato.dataengine.service.impl;

import io.ontomato.dataengine.dao.FunctionDao;

import com.alibaba.fastjson2.JSONArray;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.abcHarness.ABCHarnessProgram;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.service.*;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.ErrorText;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Lazy;
import org.springframework.stereotype.Service;

@Service
public class ABCProgramServiceImpl implements ABCProgramService {
  @Autowired private PythonExecuteService pythonExecuteService;
  @Autowired @Lazy private OntologyQueryService ontology;
  @Autowired(required = false) private ExecutedQueryTracker executedQueryTracker;
  @Autowired(required = false) private FunctionCodeExplanationService explanationService;

  @Override
  public Object[] execute(String id, ABCHarnessProgram program, String user, UserDataPermission permission,
      String lang, int timeout, String domain) throws Exception {
    var access = new QueryAccessService.Access(
        new QueryAccessService.GrantUser(user, domain), permission, null, null, null)
        .withOriginSessionToken(io.ontomato.dataengine.util.SaTokenSession.currentInteractiveTokenFor(user, domain));
    var result = FunctionPackageExecution.executeOneShot(
        id, program.getFiles(), program.getParameterValues(), null, access, lang, timeout,
        ontology, pythonExecuteService, executedQueryTracker, explanationService);
    return new Object[]{result.rows(), result.execution()};
  }

  @Override
  public Object[] execute(String id, Function function, String user, UserDataPermission permission,
      String sandbox, String lang, int timeout, String domain) throws Exception {
    return execute(id, function, user, permission, sandbox, lang, timeout, domain, new ExecutionContext(null, null, ExecutionTarget.LIVE));
  }

  @Override
  public Object[] execute(String id, Function function, String user, UserDataPermission permission,
      String sandbox, String lang, int timeout, String domain, ExecutionContext context) throws Exception {
    ExecutionTarget target = context.target();
    boolean read = Function.OPERATION_READ.equals(function.getOperation());
    if (read && context.action() != null)
      throw new IllegalArgumentException("An action requires a write program");
    // Single write-scope exit shared across live execution and sandbox trials; reads follow the
    // caller's own UserDataPermission (bounded only by any caller/sandbox target ceiling).
    // Live execution runs only published actions and strictly uses their frozen write scope without
    // falling back to the current explanation.
    List<String> writeScope = read ? List.of() : writeClassScope(function, !target.testing());
    if (target.restricted() && !read && !writeScope.isEmpty())
      target.requireClasses(writeScope);
    if (!domain.equals(function.getDomainId())) throw new IllegalArgumentException("Function is outside the current domain");
    FunctionDao.requireSupported(function, lang);
    var parameters = MetricViewBindings.values(function);
    if (read) {
      if (!context.uploadedFiles().isEmpty())
        throw new IllegalArgumentException("Read functions do not accept uploaded files");
      var access = new QueryAccessService.Access(new QueryAccessService.GrantUser(user, domain), permission, null, null, null)
          .withTarget(target)
          .withOriginSessionToken(io.ontomato.dataengine.util.SaTokenSession.currentInteractiveTokenFor(user, domain));
      var result = FunctionPackageExecution.executeSaved(id, function, parameters, access, lang, timeout, ontology, pythonExecuteService, null, executedQueryTracker);
      return new Object[]{result.rows(), result.execution()};
    }
    var authority = PythonAuthority.write(user, domain, sandbox)
        .withWriteClasses(writeScope)
        .withTarget(target);
    if (context.action() != null) authority = authority.withAction(context.action());
    if (context.executionId() != null) authority = authority.forExecution(context.executionId().toString());
    if (context.identity() != null) authority = authority.withIdentity(context.identity());
    if (context.callerCredential().present()) authority = authority.withCallerCredential(context.callerCredential());
    PythonExecuteResult result;
    try {
      result = context.uploadedFiles().isEmpty()
          ? pythonExecuteService.executeFiles(id, function.getFiles(), timeout, lang, authority, parameters)
          : pythonExecuteService.executeFiles(id, function.getFiles(), timeout, lang, authority, parameters, context.uploadedFiles());
    } catch (Exception error) {
      SessionCancelledException.throwIfCancelled(error);
      if (error instanceof InterruptedException) throw error;
      throw new ProgramExecutionException(ErrorText.programFailure(error), lang, error);
    }
    return new Object[]{null, result};
  }

  /**
   * Single write-scope exit shared by live execution, sandbox trials, and runtime grant issuance.
   * Published actions execute strictly against their publish-time frozen snapshot and never fall
   * back to the current explanation when unfrozen; unpublished drafts and trials derive write
   * classes exclusively from the current ready code explanation (never from parameters or
   * returnDef.classNames).
   */
  public static List<String> writeClassScope(Function function, boolean published) {
    if (function == null) return List.of();
    if (function.getFrozenWriteClasses() != null) {
      return List.copyOf(function.getFrozenWriteClasses());
    }
    if (published) {
      return List.of();
    }
    if (!FunctionPackage.isExplanationReady(function)) {
      return List.of();
    }
    return ActionDefinitionProjector.writeClasses(function.getCodeSegments());
  }

  public static List<String> writeClassScope(Action action) {
    if (action == null) return List.of();
    return writeClassScope(action.getFunction(), Action.STATUS_PUBLISHED.equals(action.getStatus()));
  }

  public static List<String> writeClassScope(Function function) {
    return writeClassScope(function, false);
  }

  @Override
  public JSONArray parsePythonReturn(String output, String error) throws Exception { return PythonRows.parse(output, error); }
}
