package io.ontomato.dataengine.service.impl;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.service.*;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/** Java interprets business output; all Python processes belong to the runtime. */
@Service
public class PythonExecuteServiceImpl implements PythonExecuteService {
  private final RuntimeCodeClient runtime;
  private final QueryGrantService grants;
  @Value("${WORKBENCH_INTERNAL_URL:}")
  private String workbenchInternalUrl;
  @Value("${ONTOPRAXIS_BASE_URL:}")
  private String praxisBaseUrl;

  public PythonExecuteServiceImpl(RuntimeCodeClient runtime, QueryGrantService grants) {
    this.runtime = runtime;
    this.grants = grants;
  }

  @Override
  public PythonExecuteResult execute(
      String sessionId,
      String code,
      int timeoutMinutes,
      String lang,
      PythonAuthority authority,
      JSONObject parameters,
      Map<String, String> inputFiles)
      throws Exception {
    var files = new ArrayList<FunctionFile>();
    files.add(new FunctionFile(FunctionPackage.ENTRY_PATH, code == null ? "" : code));
    for (var file : inputFiles.entrySet()) {
      if (FunctionPackage.ENTRY_PATH.equals(file.getKey()) || FunctionPackage.RESERVED_PATHS.contains(file.getKey()))
        throw new ProgramExecutionException(ProgramExecutionException.Reason.INPUT_CONFLICT, lang);
      files.add(new FunctionFile(file.getKey(), file.getValue()));
    }
    return executeFiles(sessionId, files, timeoutMinutes, lang, authority, parameters);
  }

  @Override
  public PythonExecuteResult executeFiles(
      String sessionId, List<FunctionFile> inputFiles, int timeoutMinutes, String lang,
      PythonAuthority authority, JSONObject parameters) throws Exception {
    return executeFiles(sessionId, inputFiles, timeoutMinutes, lang, authority, parameters, List.of());
  }

  @Override
  public PythonExecuteResult executeFiles(
      String sessionId, List<FunctionFile> inputFiles, int timeoutMinutes, String lang,
      PythonAuthority authority, JSONObject parameters,
      List<ActionExecutionFiles.UploadedFile> uploadedFiles) throws Exception {
    if (authority.domainId() == null)
      throw new ProgramExecutionException(ProgramExecutionException.Reason.DOMAIN_REQUIRED, lang);
    var bundle = FunctionPackage.normalize(inputFiles);
    var entry = FunctionPackage.findFile(bundle, FunctionPackage.ENTRY_PATH);
    if (entry == null)
      throw new IllegalArgumentException("Function.files must include " + FunctionPackage.ENTRY_PATH);
    PythonProgramProtocol.requireSupported(entry.getContent(), lang);
    String id =
        authority.executionId() == null ? UUID.randomUUID().toString() : authority.executionId();
    UUID.fromString(id);
    long started = System.currentTimeMillis(), timeout = Math.max(1, timeoutMinutes) * 60000L;
    if (authority.parentGrant() != null)
      timeout = Math.min(timeout, authority.parentGrant().expiresAt() - started);
    if (timeout <= 0) throw new ProgramExecutionException(ProgramExecutionException.Reason.AUTHORITY_EXPIRED, lang);
    String token = authority.purpose() == null ? null : grants.issueExecution(authority, id, started + timeout);
    List<Map<String, String>> files = new ArrayList<>();
    for (var file : bundle) files.add(Map.of("path", file.getPath(), "content", file.getContent()));
    List<ActionExecutionFiles.UploadedFile> validUploads = new ArrayList<>();
    List<Map<String, Object>> uploadedMeta = new ArrayList<>();
    if (uploadedFiles != null) {
      for (var uploaded : uploadedFiles) {
        if (uploaded == null || uploaded.path() == null
            || !uploaded.path().startsWith(FunctionPackage.UPLOADS_PREFIX)
            || uploaded.size() <= 0L
            || uploaded.content() == null) {
          throw new IllegalArgumentException("Uploaded runtime files must be staged under " + FunctionPackage.UPLOADS_PREFIX);
        }
        validUploads.add(uploaded);
        uploadedMeta.add(Map.of("path", uploaded.path(), "size", uploaded.size()));
      }
    }
    files.add(Map.of("path", "query_runtime.py", "content", runtime.pythonHelper()));
    files.add(
        Map.of(
            "path",
            "parameters.json",
            "content",
            JSON.toJSONString(
                parameters == null ? new JSONObject() : parameters,
                com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue)));
    // The identity snapshot goes in after the caller's files, and only when one was established: a
    // file the caller could supply would be a parameter under another name, and an empty snapshot
    // would say "this subject has no roles" where the truth is "nobody asked".
    if (authority.identity() != null)
      files.add(
          Map.of(
              "path",
              "identity.json",
              "content",
              JSON.toJSONString(
                  authority.identity(),
                  com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue)));
    Map<String, String> values = new java.util.HashMap<>();
    Map<String, Object> callbacks = new java.util.HashMap<>();
    if (runtime.ontologyUrl() != null && !runtime.ontologyUrl().isBlank()) {
      callbacks.put("ontology", runtime.ontologyUrl());
    }
    if (workbenchInternalUrl != null && !workbenchInternalUrl.isBlank()) {
      callbacks.put("praxis", workbenchInternalUrl.replaceAll("/+$", "") + "/api/praxis");
      if (authority.action() != null)
        callbacks.put("knowledge", workbenchInternalUrl.replaceAll("/+$", "") + "/api/episteme");
      if (authority.action() != null && authority.target() != null && authority.target().testing())
        callbacks.put("knowledgeTrial", true);
    } else if (praxisBaseUrl != null && !praxisBaseUrl.isBlank()) {
      callbacks.put("praxis", praxisBaseUrl.replaceAll("/+$", ""));
    }
    Map<String, String> attribution = new java.util.HashMap<>();
    String actorUserId = authority.initiatorUserId() != null ? authority.initiatorUserId() : authority.userId();
    if (actorUserId != null && !actorUserId.isBlank()) {
      attribution.put("actorUserId", actorUserId);
    }
    if (authority.action() != null) {
      attribution.put("callerKind", "action");
      if (authority.action().actionId() != null && !authority.action().actionId().isBlank()) {
        attribution.put("callerId", authority.action().actionId());
      }
    } else if (authority.purpose() != null && !authority.purpose().isBlank()) {
      attribution.put("callerKind", authority.purpose());
    } else {
      attribution.put("callerKind", "code_execution");
    }
    Map<String, String> secrets = new java.util.HashMap<>();
    if (token != null) secrets.put("ONTOMATO_TK", token);
    if (authority.callerToken() != null) secrets.put("ONTOMATO_CALLER_TK", authority.callerToken());
    if (authority.callerApiKey() != null)
      secrets.put("ONTOMATO_CALLER_APIKEY", authority.callerApiKey());
    Map<String, Object> request = new java.util.LinkedHashMap<>();
    request.put("language", "python");
    request.put("locale", lang == null ? "en" : lang);
    request.put("files", files);
    if (!uploadedMeta.isEmpty()) request.put("uploadedFiles", uploadedMeta);
    request.put("entry", FunctionPackage.ENTRY_PATH);
    request.put("arguments", List.of());
    request.put("outputPaths", token == null ? List.of() : List.of("query-status.json"));
    request.put("environment", Map.of("values", values, "secrets", secrets));
    if (!callbacks.isEmpty()) request.put("callbacks", callbacks);
    if (!attribution.isEmpty()) request.put("attribution", attribution);
    request.put("libraries", List.of());
    request.put("limits", Map.of("wallTimeMs", timeout, "cpuSeconds", Math.max(1, timeoutMinutes) * 60));
    boolean settled = false;
    try {
      if (Thread.currentThread().isInterrupted() || BackendSessionEntrance.isCancelled(sessionId))
        throw new SessionCancelledException(sessionId);
      if (validUploads.isEmpty()) {
        runtime.request(authority.domainId(), sessionId, "/v1/code-executions", "POST", request, id);
      } else {
        runtime.requestMultipart(authority.domainId(), sessionId, request, validUploads, id, timeout);
      }
      JSONObject snapshot;
      while (true) {
        if (Thread.currentThread().isInterrupted() || BackendSessionEntrance.isCancelled(sessionId))
          throw new SessionCancelledException(sessionId);
        if (authority.parentGrant() != null)
          grants.verify(
              authority.parentGrant().token(),
              authority.parentGrant().runId());
        snapshot = runtime.execution(authority.domainId(), id);
        if (!"running".equals(snapshot.getString("status"))) {
          settled = true;
          break;
        }
        if (System.currentTimeMillis() > started + timeout + 1000)
          throw new ProgramExecutionException(ProgramExecutionException.Reason.TIMED_OUT, lang);
        Thread.sleep(100);
      }
      PythonExecuteResult result = new PythonExecuteResult();
      List<String> outputs = snapshot.getJSONArray("outputs").stream()
          .map(item -> ((JSONObject) item).getString("name")).toList();
      result.setResult(
          outputs.contains("stdout") ? runtime.output(authority.domainId(), id, "stdout") : null);
      String stderr = outputs.contains("stderr") ? runtime.output(authority.domainId(), id, "stderr") : null;
      // A successful process may write warnings to stderr (for example Python's own deprecation
      // notices). The host owns execution failure: status, exit code and its error message.
      if (!"stopped".equals(snapshot.getString("status"))
          || !Integer.valueOf(0).equals(snapshot.getInteger("exitCode"))
          || snapshot.getString("errorMessage") != null
          || snapshot.getString("egressDenialMessage") != null) {
        result.setError(io.ontomato.dataengine.util.ErrorText.pythonError(
            stderr,
            grants.queryError(authority.domainId(), id),
            snapshot.getString("egressDenialMessage"),
            files.stream().map(file -> file.get("path")).toList(), lang));
        result.setResult(null);
      }
      if (outputs.contains("query-status.json")) {
        JSONObject marker =
            JSON.parseObject(runtime.output(authority.domainId(), id, "query-status.json"));
        if (Boolean.TRUE.equals(marker.getBoolean("truncated"))) result.setPartialQuery(marker);
      }
      result.setSpendTime(System.currentTimeMillis() - started);
      return result;
    } finally {
      boolean interrupted = Thread.interrupted();
      try {
        if (!settled) runtime.closeIntent(authority.domainId(), id);
      } finally {
        grants.revoke(authority.domainId(), id);
        if (interrupted) Thread.currentThread().interrupt();
      }
    }
  }
}
