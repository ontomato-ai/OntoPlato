package io.ontomato.dataengine.logging;

import static org.junit.jupiter.api.Assertions.*;
import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import java.nio.charset.StandardCharsets;
import org.junit.jupiter.api.Test;

class ServiceLogContractTest {
  @Test void javaUsesTheSameLineAndUtf8TruncationExamplesAsNode() throws Exception {
    JSONObject fixtures;
    try (var input = getClass().getResourceAsStream("/service-logging-fixtures.json")) {
      fixtures = JSON.parseObject(new String(input.readAllBytes(), StandardCharsets.UTF_8));
    }
    for (Object item : fixtures.getJSONArray("lines")) {
      JSONObject example = (JSONObject) item;
      var normalized = ServiceLogFormat.normalize(example.getJSONObject("event"));
      assertEquals(example.getString("line"), ServiceLogFormat.line(normalized) + "\n", example.getString("name"));
    }
    for (Object item : fixtures.getJSONArray("truncation")) {
      JSONObject example = (JSONObject) item;
      String actual = ServiceLogFormat.bound(example.getString("input"), example.getIntValue("fieldLimitBytes"));
      assertEquals(example.getString("encodedValue"), ServiceLogFormat.quote(actual), example.getString("name"));
    }
    for (Object item : fixtures.getJSONArray("redaction")) {
      JSONObject example = (JSONObject) item;
      assertEquals(example.getString("expected"), ServiceLogFormat.redact(example.getString("input")), example.getString("name"));
    }
  }
  @Test void debugLogsRedactCredentialHeadersAndConfigWhileKeepingNonSensitiveHeadersReadable(@org.junit.jupiter.api.io.TempDir java.nio.file.Path directory) throws Exception {
    String xml = java.nio.file.Files.readString(java.nio.file.Path.of("conf-defaults/log4j2.xml"))
      .replace("${env:ONTOLOGY_LOG_DIR:-./logs}", directory.toString().replace("&", "&amp;").replace("<", "&lt;"))
      .replace("${env:LOG_LEVEL:-INFO}", "DEBUG");
    var bytes = new java.io.ByteArrayOutputStream();
    var original = System.out;
    var context = new org.apache.logging.log4j.core.LoggerContext("service-log-redaction");
    try {
      System.setOut(new java.io.PrintStream(bytes, true, StandardCharsets.UTF_8));
      var source = new org.apache.logging.log4j.core.config.ConfigurationSource(new java.io.ByteArrayInputStream(xml.getBytes(StandardCharsets.UTF_8)));
      context.start(new org.apache.logging.log4j.core.config.xml.XmlConfiguration(context, source));
      context.getLogger("org.apache.coyote.http11.Http11InputBuffer").debug(
        "Received [POST /ontology/authoring/draft HTTP/1.1\r\n"
        + "host: ontology:18087\r\n"
        + "content-type: application/json\r\n"
        + "x-ontomato-query-service-token: svc-token-secret-value\r\n"
        + "authorization: Bearer jwt-secret-value\r\n"
        + "cookie: JSESSIONID=sid-secret; ontomato_app_entry=entry-secret\r\n"
        + "x-api-key: op_api_secret\r\n"
        + "tk: user-tk-secret\r\n"
        + "x-correlation-id: corr-debug-1\r\n\r\n]");
      context.getLogger("org.apache.http.headers").debug(
        "http-outgoing-0 >> X-Ontopraxis-Admin-Token: praxis-secret-value",
        new IllegalStateException("Upstream rejected Authorization: Bearer stack-secret-value for postgres://ontomato:db-secret@127.0.0.1:5432/ontoplato"));
    } finally { context.stop(); System.setOut(original); }
    String console = bytes.toString(StandardCharsets.UTF_8);
    assertEquals(java.nio.file.Files.readString(directory.resolve("ontology.log")), console);
    for (String leaked : java.util.List.of(
        "svc-token-secret-value", "jwt-secret-value", "sid-secret", "entry-secret",
        "op_api_secret", "user-tk-secret", "praxis-secret-value", "stack-secret-value", "db-secret")) {
      assertFalse(console.contains(leaked), "Credential value leaked into log: " + leaked);
    }
    assertTrue(console.contains("host: ontology:18087"));
    assertTrue(console.contains("content-type: application/json"));
    assertTrue(console.contains("x-correlation-id: corr-debug-1"));
    assertTrue(console.contains("x-ontomato-query-service-token: [REDACTED]"));
    assertTrue(console.contains("authorization: [REDACTED]"));
    assertTrue(console.contains("cookie: [REDACTED]"));
    assertTrue(console.contains("x-api-key: [REDACTED]"));
    assertTrue(console.contains("tk: [REDACTED]"));
    assertTrue(console.contains("X-Ontopraxis-Admin-Token: [REDACTED]"));
    assertTrue(console.contains("postgres://ontomato:[REDACTED]@127.0.0.1:5432/ontoplato"));
  }
  @Test void saTokenLogRoutesThroughServiceLogPolicyAndRedactsJwtSecretAndTokens(@org.junit.jupiter.api.io.TempDir java.nio.file.Path directory) throws Exception {
    String xml = java.nio.file.Files.readString(java.nio.file.Path.of("conf-defaults/log4j2.xml"))
      .replace("${env:ONTOLOGY_LOG_DIR:-./logs}", directory.toString().replace("&", "&amp;").replace("<", "&lt;"));
    var bytes = new java.io.ByteArrayOutputStream();
    var originalOut = System.out;
    var previousLog = cn.dev33.satoken.SaManager.getLog();
    var previousConfig = cn.dev33.satoken.SaManager.getConfig();
    var context = new org.apache.logging.log4j.core.LoggerContext("service-log-satoken");
    try {
      System.setOut(new java.io.PrintStream(bytes, true, StandardCharsets.UTF_8));
      var source = new org.apache.logging.log4j.core.config.ConfigurationSource(new java.io.ByteArrayInputStream(xml.getBytes(StandardCharsets.UTF_8)));
      context.start(new org.apache.logging.log4j.core.config.xml.XmlConfiguration(context, source));
      var saLog = new ServiceLogSaLog(context.getLogger("cn.dev33.satoken"));
      cn.dev33.satoken.SaManager.setLog(saLog);
      cn.dev33.satoken.SaManager.setConfig(new cn.dev33.satoken.config.SaTokenConfig()
        .setIsPrint(false).setIsLog(true).setJwtSecretKey("sa-jwt-signing-secret-999"));
      String sampleJwt = "eyJ0eXAiOiJKV1QiLCJhbGciOiJIUzI1NiJ9.eyJsb2dpbklkIjoiMTAwMDEifQ.sig_secret_value_123";
      saLog.info("SaSession [tk:login:token-session:{}] created", sampleJwt);
      saLog.info("Account {} signed in, token={}", "10001", sampleJwt);
    } finally {
      context.stop();
      System.setOut(originalOut);
      cn.dev33.satoken.SaManager.setLog(previousLog);
      if (previousConfig != null) cn.dev33.satoken.SaManager.setConfig(previousConfig);
    }
    String console = bytes.toString(StandardCharsets.UTF_8);
    assertEquals(java.nio.file.Files.readString(directory.resolve("ontology.log")), console);
    assertFalse(console.contains("sa-jwt-signing-secret-999"));
    assertFalse(console.contains("sig_secret_value_123"));
    assertFalse(console.contains("SA [INFO]"));
    assertTrue(console.contains("module=\"cn.dev33.satoken\""));
    assertTrue(console.contains("jwtSecretKey=[REDACTED]"));
    assertTrue(console.contains("SaSession [tk:login:token-session:[REDACTED]] created"));
    assertTrue(console.contains("Account 10001 signed in, token=[REDACTED]"));
  }
  @Test void configuredConsoleAndFileContainTheSameSingleLine(@org.junit.jupiter.api.io.TempDir java.nio.file.Path directory) throws Exception {
    String xml = java.nio.file.Files.readString(java.nio.file.Path.of("conf-defaults/log4j2.xml"))
      .replace("${env:ONTOLOGY_LOG_DIR:-./logs}", directory.toString().replace("&", "&amp;").replace("<", "&lt;"));
    var bytes = new java.io.ByteArrayOutputStream();
    var original = System.out;
    var context = new org.apache.logging.log4j.core.LoggerContext("service-log-contract");
    try {
      System.setOut(new java.io.PrintStream(bytes, true, StandardCharsets.UTF_8));
      var source = new org.apache.logging.log4j.core.config.ConfigurationSource(new java.io.ByteArrayInputStream(xml.getBytes(StandardCharsets.UTF_8)));
      context.start(new org.apache.logging.log4j.core.config.xml.XmlConfiguration(context, source));
      context.getLogger("contract").error("failure", new IllegalArgumentException("diagnostic\ntext"));
    } finally { context.stop(); System.setOut(original); }
    String console = bytes.toString(StandardCharsets.UTF_8);
    assertEquals(java.nio.file.Files.readString(directory.resolve("ontology.log")), console);
    assertEquals(1, console.chars().filter(c -> c == '\n').count());
  }

  @Test void asynchronousContextIsCapturedAndRestored() throws Exception {
    org.apache.logging.log4j.ThreadContext.clearAll();
    java.util.concurrent.atomic.AtomicReference<String> observed = new java.util.concurrent.atomic.AtomicReference<>();
    Runnable task;
    try (var ignored = ServiceLogContext.open(java.util.Map.of("correlationId", "first-request", "userId", "first-user"))) {
      task = ServiceLogContext.wrap(() -> observed.set(org.apache.logging.log4j.ThreadContext.get("correlationId") + ":" + org.apache.logging.log4j.ThreadContext.get("userId")));
    }
    try (var ignored = ServiceLogContext.open(java.util.Map.of("correlationId", "second-request"))) {
      task.run();
      assertEquals("first-request:first-user", observed.get());
      assertEquals("second-request", org.apache.logging.log4j.ThreadContext.get("correlationId"));
      assertNull(org.apache.logging.log4j.ThreadContext.get("userId"));
    }
    assertNull(org.apache.logging.log4j.ThreadContext.get("correlationId"));
  }

  @Test void javaBackendAppendRestoresTheObservedShapeAndPositions() {
    ServiceLogStore store = org.mockito.Mockito.mock(ServiceLogStore.class);
    io.ontomato.dataengine.dao.SessionRegistryDao sessions = org.mockito.Mockito.mock(io.ontomato.dataengine.dao.SessionRegistryDao.class);
    var controller = new io.ontomato.dataengine.controller.ObserveLogController(store, sessions);
    var management = org.mockito.Mockito.mock(io.ontomato.dataengine.service.authorization.ManagementRequestAccess.class);
    org.springframework.test.util.ReflectionTestUtils.setField(controller, "management", management);
    io.ontomato.dataengine.panelreads.WorkbenchPanelRead read = org.springframework.test.util.ReflectionTestUtils.invokeMethod(controller, "serviceLogBackendLines");
    var subject = org.mockito.Mockito.mock(io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext.class);

    read.appendAdmission().admit(subject, java.util.Map.of("source", "backend"));
    org.mockito.Mockito.verify(management).require(subject, "records.monitoring.logs.read");
    org.mockito.Mockito.verifyNoInteractions(store);

    java.util.Map<String, Object> event = new java.util.LinkedHashMap<>();
    event.put("id", "4e253e2d-0000-4000-8000-000000000001"); event.put("time", "2026-11-29T00:00:00.000Z");
    event.put("level", "ERROR"); event.put("service", "ontology"); event.put("module", "http"); event.put("instanceId", "node-a");
    event.put("correlationId", "corr"); event.put("domainId", "domain"); event.put("userId", "user"); event.put("runId", "run");
    event.put("sessionId", "session"); event.put("kind", "http"); event.put("message", "backend failure line");
    event.put("method", "GET"); event.put("path", "/x"); event.put("status", 500); event.put("durationMs", 17); event.put("outcome", "failure");
    event.put("stack", "first line\nsecond line");
    String line = ServiceLogFormat.line(ServiceLogFormat.normalize(event));
    java.util.Map<String, Object> stored = new java.util.LinkedHashMap<>();
    stored.put("id", event.get("id")); stored.put("time", event.get("time")); stored.put("level", "FATAL"); stored.put("module", "http");
    stored.put("line", line); stored.put("instanceId", "node-a"); stored.put("correlationId", "corr"); stored.put("domainId", "domain");
    stored.put("userId", "user"); stored.put("runId", "run"); stored.put("sessionId", "session");
    var rows = new ServiceLogStore.ResumeBatch(java.util.List.of(new ServiceLogStore.ResumeRow(stored)), null, "r1:10:0", "r1:9:0", false);
    org.mockito.Mockito.when(store.readResumeBatch("r1:8:0", 200, java.util.Map.of("minLevel", "ERROR"))).thenReturn(rows);
    org.mockito.Mockito.when(store.readResumeBatch("r1:8:0", 200, java.util.Map.of("minLevel", "WARN"))).thenReturn(rows);

    var batch = read.appendHandler().append(subject, java.util.Map.of("source", "backend", "level", "error", "keyword", "FAILURE"), "r1:8:0");
    assertEquals("r1:10:0", batch.next()); assertEquals("r1:9:0", batch.position()); assertEquals(2000L, batch.readAfterMs());
    assertNull(batch.gap());
    assertEquals(fields(
      "source", "backend", "time", "2026-11-29T00:00:00.000Z", "level", "error",
      "correlationId", "corr", "runId", "run", "domainId", "domain", "sessionId", "session",
      "context", "http", "backendNodeId", "node-a", "logId", event.get("id"),
      "message", "backend failure line", "error", "first line\nsecond line", "durationMs", 17L), batch.items().getFirst());

    var filtered = read.appendHandler().append(subject, java.util.Map.of("source", "backend", "level", "warn", "keyword", "FAILURE"), "r1:8:0");
    assertEquals(java.util.List.of(), filtered.items());
    assertEquals("r1:10:0", filtered.next());
    assertNull(filtered.position());
    assertEquals(2000L, filtered.readAfterMs());
  }

  @Test void javaBackendAppendKeepsScanProgressWhenFiltersRemoveEveryRow() {
    ServiceLogStore store = org.mockito.Mockito.mock(ServiceLogStore.class);
    var controller = new io.ontomato.dataengine.controller.ObserveLogController(store, org.mockito.Mockito.mock(io.ontomato.dataengine.dao.SessionRegistryDao.class));
    org.springframework.test.util.ReflectionTestUtils.setField(controller, "management", org.mockito.Mockito.mock(io.ontomato.dataengine.service.authorization.ManagementRequestAccess.class));
    io.ontomato.dataengine.panelreads.WorkbenchPanelRead read = org.springframework.test.util.ReflectionTestUtils.invokeMethod(controller, "serviceLogBackendLines");
    java.util.Map<String, Object> event = ServiceLogFormat.normalize(java.util.Map.of(
      "id", "4e253e2d-0000-4000-8000-000000000002", "time", "2026-11-29T00:00:00.000Z", "level", "INFO",
      "service", "ontology", "module", "app", "kind", "app", "message", "unmatched"));
    java.util.Map<String, Object> stored = java.util.Map.of(
      "id", event.get("id"), "time", event.get("time"), "level", "INFO", "module", "app", "line", ServiceLogFormat.line(event));
    org.mockito.Mockito.when(store.readResumeBatch("r1:8:0", 200, java.util.Map.of()))
      .thenReturn(new ServiceLogStore.ResumeBatch(java.util.List.of(new ServiceLogStore.ResumeRow(stored)), null, "r1:10:0", "r1:9:0", true));

    var batch = read.appendHandler().append(null, java.util.Map.of("source", "backend", "keyword", "missing"), "r1:8:0");
    assertEquals(java.util.List.of(), batch.items()); assertEquals("r1:10:0", batch.next());
    assertNull(batch.position()); assertEquals(0L, batch.readAfterMs());
  }

  @Test void javaBackendAppendDeliversTheRetentionWarningAsItsOwnConsumableBatch() {
    ServiceLogStore store = org.mockito.Mockito.mock(ServiceLogStore.class);
    var controller = new io.ontomato.dataengine.controller.ObserveLogController(store, org.mockito.Mockito.mock(io.ontomato.dataengine.dao.SessionRegistryDao.class));
    org.springframework.test.util.ReflectionTestUtils.setField(controller, "management", org.mockito.Mockito.mock(io.ontomato.dataengine.service.authorization.ManagementRequestAccess.class));
    io.ontomato.dataengine.panelreads.WorkbenchPanelRead read = org.springframework.test.util.ReflectionTestUtils.invokeMethod(controller, "serviceLogBackendLines");
    org.mockito.Mockito.when(store.readResumeBatch("r1:4:0", 200, java.util.Map.of()))
      .thenReturn(new ServiceLogStore.ResumeBatch(java.util.List.of(), new ServiceLogStore.ResumeGap("r1:4:8"), "r1:5:8", "r1:4:8", true));

    var batch = read.appendHandler().append(null, java.util.Map.of("source", "backend"), "r1:4:0");
    assertEquals(java.util.List.of(java.util.Map.of("source", "backend", "level", "warn",
      "message", "live log history is incomplete; some lines may be missing")), batch.items());
    assertEquals("r1:5:8", batch.next()); assertEquals("r1:4:8", batch.position());
    assertEquals(Boolean.TRUE, batch.gap()); assertEquals(0L, batch.readAfterMs());
  }

  @Test void javaBackendAppendPreservesStorageFailuresAndRejectsForeignSourceOrLegacyPositions() {
    ServiceLogStore store = org.mockito.Mockito.mock(ServiceLogStore.class);
    var controller = new io.ontomato.dataengine.controller.ObserveLogController(store, org.mockito.Mockito.mock(io.ontomato.dataengine.dao.SessionRegistryDao.class));
    org.springframework.test.util.ReflectionTestUtils.setField(controller, "management", org.mockito.Mockito.mock(io.ontomato.dataengine.service.authorization.ManagementRequestAccess.class));
    io.ontomato.dataengine.panelreads.WorkbenchPanelRead read = org.springframework.test.util.ReflectionTestUtils.invokeMethod(controller, "serviceLogBackendLines");
    org.mockito.Mockito.when(store.readResumeBatch("old", 200, java.util.Map.of()))
      .thenThrow(new ServiceLogStore.QueryException(503, "LOG_STORE_UNAVAILABLE", "Service log store is unavailable"));

    var failure = assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
      () -> read.appendHandler().append(null, java.util.Map.of("source", "backend"), "old"));
    assertEquals("LOG_STORE_UNAVAILABLE", failure.code()); assertEquals("Service log store is unavailable", failure.getMessage());
    assertThrows(org.springframework.web.server.ResponseStatusException.class,
      () -> read.appendHandler().append(null, java.util.Map.of("source", "workbench"), "r1:0:0"));
    var legacy = assertThrows(io.ontomato.dataengine.service.OwnerRefusal.class,
      () -> read.appendHandler().append(null, java.util.Map.of("source", "backend"), 20));
    assertEquals("INVALID_LOG_QUERY", legacy.code());
  }

  @Test void javaParsesStoredLinesWithTheSharedLogGrammar() {
    var normalized = ServiceLogFormat.normalize(fields(
      "id", "4e253e2d-0000-4000-8000-000000000003", "time", "2026-11-29T00:00:00.000Z", "level", "INFO",
      "service", "ontology", "module", "app", "instanceId", "node", "kind", "downstream", "message", "quoted \"message\"",
      "target", "ontology", "durationMs", 12, "outcome", "success", "stack", "line one\nline two"));
    var parsed = ServiceLogFormat.parseLine(ServiceLogFormat.line(normalized));
    assertEquals("quoted \"message\"", parsed.get("message"));
    assertEquals("line one\nline two", parsed.get("stack"));
    assertEquals(12L, parsed.get("durationMs"));
    assertNull(ServiceLogFormat.parseLine("not a service log line"));
  }

  private static java.util.Map<String, Object> fields(Object... values) {
    java.util.Map<String, Object> out = new java.util.LinkedHashMap<>();
    for (int i = 0; i < values.length; i += 2) out.put((String) values[i], values[i + 1]);
    return out;
  }

}
