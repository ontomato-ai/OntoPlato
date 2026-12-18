package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.openapi.OntologyQueryOpenApi;
import io.ontomato.dataengine.service.*;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.media.Content;
import io.swagger.v3.oas.annotations.media.Schema;
import io.swagger.v3.oas.annotations.responses.ApiResponse;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import org.springframework.core.io.ClassPathResource;
import org.springframework.core.io.Resource;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
public class OntologyQueryController {
  public static final String OPENAPI_PATH = "/openapi.json";

  @ExceptionHandler(SandboxException.class)
  public ResponseEntity<JSONObject> sandboxFailure(SandboxException failure) {
    JSONObject body = JSONObject.of("code", failure.getCode(), "message", failure.getReason());
    if (!failure.missingClasses().isEmpty()) {
      body.put("missingClasses", failure.missingClasses());
    }
    return ResponseEntity.status(failure.getStatusCode()).body(body);
  }
  private final QueryAccessService authorization;
  private final OntologyQueryService ontology;
  private final QueryOutputService outputs;
  private final QueryJobService jobs;

  public OntologyQueryController(
      QueryAccessService authorization,
      OntologyQueryService ontology,
      QueryOutputService outputs,
      QueryJobService jobs) {
    this.authorization = authorization;
    this.ontology = ontology;
    this.outputs = outputs;
    this.jobs = jobs;
  }

  @org.springframework.beans.factory.annotation.Autowired
  private io.ontomato.dataengine.service.agent.OntologyAgentAccess agentAccess;

  @org.springframework.beans.factory.annotation.Autowired
  private MetricParameterForms metricForms;

  private QueryAccessService.Access access(HttpServletRequest request) {
    var access = authorization.access(request);
    String caller = request.getHeader("X-Ontomato-Retrieval-Caller-Id");
    return access.grant() == null && caller != null ? agentAccess.scopedQuery(access, caller) : access;
  }
  @GetMapping(OPENAPI_PATH)
  public ResponseEntity<Resource> openApi(HttpServletRequest request) {
    authorization.access(request);
    return ResponseEntity.ok().contentType(MediaType.APPLICATION_JSON)
        .body(new ClassPathResource(OntologyQueryOpenApi.RESOURCE));
  }

  @Operation(summary = "Get the visible ontology overview",
      responses = @ApiResponse(responseCode = "200", description = "Successful query",
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/Overview"))))
  @GetMapping("/ontology/query/overview")
  public Object overview(HttpServletRequest request) {
    return ontology.overview(access(request));
  }
  @Operation(summary = "Get the schema of visible ontology classes",
      requestBody = @io.swagger.v3.oas.annotations.parameters.RequestBody(required = true,
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/SchemaRequest"))),
      responses = @ApiResponse(responseCode = "200", description = "Successful query",
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/OntologySchema"))))
  @PostMapping("/ontology/query/schema")
  public Object schema(@RequestBody JSONObject body, HttpServletRequest request) {
    return ontology.schema(body.getList("classNames", String.class), access(request));
  }
  @Operation(summary = "Recall published metrics for a natural-language question",
      requestBody = @io.swagger.v3.oas.annotations.parameters.RequestBody(required = true,
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/MetricRecallRequest"))),
      responses = @ApiResponse(responseCode = "200", description = "Successful query",
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/MetricRecall"))))
  @PostMapping("/ontology/query/metrics/recall")
  public Object recall(@RequestBody JSONObject body, HttpServletRequest request) {
    return ontology.recall(body, access(request));
  }
  @Operation(summary = "List distinct values of a text attribute",
      requestBody = @io.swagger.v3.oas.annotations.parameters.RequestBody(required = true,
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/DistinctValuesRequest"))),
      responses = @ApiResponse(responseCode = "200", description = "Successful query",
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/DistinctValues"))))
  @PostMapping("/ontology/query/distinct-values")
  public Object distinct(@RequestBody JSONObject body, HttpServletRequest request) {
    return ontology.distinct(body, access(request));
  }
  @Operation(summary = "Run one read-only ontology DSL query",
      requestBody = @io.swagger.v3.oas.annotations.parameters.RequestBody(required = true,
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/DslRequest"))),
      responses = @ApiResponse(responseCode = "200", description = "Successful query",
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/DslResult"))))
  @PostMapping("/ontology/query/execute-dsl")
  public Object executeDsl(@RequestBody JSONObject body, HttpServletRequest request) {
    if (body.size() != 1 || !(body.get("dsl") instanceof Map<?, ?> dsl) || dsl.isEmpty())
      throw new IllegalArgumentException("Expected a single non-empty DSL object in the dsl property");
    var result = ontology.execute(body.getJSONObject("dsl"), access(request));
    validateSingleTableResult(result);
    return result;
  }

  @PostMapping("/internal/ontology/query/vector-attachment")
  public ResponseEntity<Resource> vectorAttachment(@RequestBody JSONObject body, HttpServletRequest request) {
    if (request.getAttribute(QueryGrantService.ATTRIBUTE) == null)
      throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "A Python execution grant is required");
    var file = ontology.vectorAttachment(body, access(request));
    // The relay strips transport Content-Length when forwarding decoded responses.
    return ResponseEntity.ok().contentType(MediaType.APPLICATION_OCTET_STREAM)
        .header("X-Ontomato-File-Bytes", Long.toString(file.length()))
        .body(new org.springframework.core.io.FileSystemResource(file));
  }

  private static void validateSingleTableResult(Map<String, Object> result) {
    Object rawData = result == null ? null : result.get("data");
    if (!(rawData instanceof java.util.List<?> data) || data.size() != 1
        || !(data.get(0) instanceof Map<?, ?> datum)
        || !(datum.get("answer") instanceof java.util.List<?> rows)) {
      throw new IllegalArgumentException("Ontology DSL query must return a single table");
    }
    for (Object row : rows) {
      if (!(row instanceof Map<?, ?>)) {
        throw new IllegalArgumentException("Ontology DSL result rows must be objects");
      }
    }
  }
  @Operation(summary = "Search published metrics",
      requestBody = @io.swagger.v3.oas.annotations.parameters.RequestBody(required = true,
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/MetricSearchRequest"))),
      responses = @ApiResponse(responseCode = "200", description = "Successful query",
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/MetricSearch"))))
  @PostMapping("/ontology/query/metrics/search")
  public Object metrics(@RequestBody JSONObject body, HttpServletRequest request) {
    return ontology.metrics(body, access(request));
  }
  @PostMapping("/ontology/query/metrics/describe")
  public Object describeMetric(@RequestBody JSONObject body, HttpServletRequest request) {
    return ontology.describeMetric(body.getString("id"), access(request));
  }
  @PostMapping("/ontology/query/metrics/parameter-form")
  public Object metricForm(@RequestBody JSONObject body, HttpServletRequest request) {
    io.ontomato.dataengine.service.agent.AgentJson.fields(body, "id", "parameters");
    return metricForms.form(io.ontomato.dataengine.service.agent.AgentJson.text(body, "id"),
        body.getJSONObject("parameters"), access(request), language(request));
  }
  @PostMapping("/ontology/query/metrics/parse-parameters")
  public Object metricParameters(@RequestBody JSONObject body, HttpServletRequest request) {
    io.ontomato.dataengine.service.agent.AgentJson.fields(body, "id", "revision", "parameters", "values");
    if (!(body.get("values") instanceof Map<?, ?> values)
        || values.values().stream().anyMatch(value -> !(value instanceof String)))
      throw new IllegalArgumentException("Parameter values must be text keyed by parameter name");
    return metricForms.parse(body.getString("id"), body.getString("revision"), body.getJSONObject("parameters"),
        body.getJSONObject("values"), access(request), language(request));
  }
  @Operation(summary = "Search business knowledge",
      requestBody = @io.swagger.v3.oas.annotations.parameters.RequestBody(required = true,
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/KnowledgeSearchRequest"))),
      responses = @ApiResponse(responseCode = "200", description = "Successful query",
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/KnowledgeSearch"))))
  @PostMapping("/ontology/query/knowledge/search")
  public Object knowledge(@RequestBody JSONObject body, HttpServletRequest request) {
    return ontology.knowledge(body, access(request));
  }

  @Operation(summary = "Run a published metric at a specific revision",
      requestBody = @io.swagger.v3.oas.annotations.parameters.RequestBody(required = true,
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/MetricExecuteRequest"))),
      responses = @ApiResponse(responseCode = "200", description = "Successful query",
          content = @Content(mediaType = "application/json", schema = @Schema(ref = "#/components/schemas/MetricResult"))))
  @PostMapping("/ontology/query/metrics/execute")
  public Object metric(@RequestBody JSONObject body, HttpServletRequest request) throws Exception {
    return outputs.executeMetric(body, access(request), language(request));
  }

  @PostMapping("/ontology/query/outputs")
  @ResponseStatus(HttpStatus.ACCEPTED)
  public Object output(@RequestBody JSONObject body, HttpServletRequest request) {
    var access = access(request);
    if (access.grant() != null)
      throw new PlatformRefusalException(
          HttpStatus.FORBIDDEN, "CREDENTIAL_SCOPE", "Final output requires the end user credential");
    String id = body.getString("submissionId"), lang = language(request);
    String kind = body.getJSONObject("recipe").getString("kind");
    if (!java.util.Set.of("files", "metric").contains(kind))
      throw new IllegalArgumentException("New outputs require a files bundle or metric reference");
    if ("files".equals(kind)) {
      var recipe = body.getJSONObject("recipe");
      var accepted = FunctionPackage.accept(FunctionPackage.parseFilesInput(recipe.get("files")), java.util.List.of(), lang);
      var normalized = new com.alibaba.fastjson2.JSONArray();
      for (var file : accepted)
        normalized.add(JSONObject.of("path", file.getPath(), "content", file.getContent()));
      recipe.put("files", normalized);
    }
    return jobs.start(
        id,
        access.user(),
        "output",
        body,
        sessionId ->
            outputs.execute(
                sessionId,
                body.getJSONObject("recipe"),
                body.getJSONObject("sourceAnalysis"),
                access,
                lang));
  }

  @GetMapping("/ontology/query/outputs/{id}")
  public Object outputStatus(@PathVariable String id, HttpServletRequest request) {
    return jobs.get(id, access(request).user(), "output");
  }

  @PostMapping("/ontology/query/outputs/{id}/cancel")
  public Object outputCancel(@PathVariable String id, HttpServletRequest request) throws Exception {
    return jobs.cancel(id, access(request).user(), "output");
  }

  private String language(HttpServletRequest request) {
    String value = request.getHeader("Accept-Language");
    return value == null ? "en" : value;
  }
}
