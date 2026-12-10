package io.ontomato.dataengine.openapi;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.controller.OntologyQueryController;
import io.swagger.v3.oas.annotations.Operation;
import io.swagger.v3.oas.annotations.media.Content;
import java.io.IOException;
import java.lang.reflect.Method;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HashSet;
import java.util.Set;
import org.springframework.core.io.ClassPathResource;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;

/** Generates the public query contract at build time from explicitly annotated Spring handlers. */
public final class OntologyQueryOpenApi {
  public static final String RESOURCE = "ontology-contracts/query-openapi.json";
  private static final String GATEWAY_PREFIX = "/api/data-query";
  private static final ObjectMapper JSON = new ObjectMapper();

  private OntologyQueryOpenApi() {}

  public static void main(String[] args) throws IOException {
    Path target = Path.of(args[0]);
    Files.createDirectories(target.getParent());
    Files.writeString(target, JSON.writerWithDefaultPrettyPrinter().writeValueAsString(document(args[1])) + "\n");
  }

  /** Reads the same build artifact served to callers without scanning controllers at runtime. */
  public static Set<String> dataEnginePaths() throws IOException {
    try (var source = new ClassPathResource(RESOURCE).getInputStream()) {
      Set<String> paths = new HashSet<>();
      paths.add(OntologyQueryController.OPENAPI_PATH);
      JSON.readTree(source).required("paths").fieldNames()
          .forEachRemaining(path -> paths.add(path.substring(GATEWAY_PREFIX.length())));
      return paths;
    }
  }

  private static ObjectNode document(String version) throws IOException {
    ObjectNode document = JSON.createObjectNode();
    document.put("openapi", "3.1.0");
    document.putObject("info")
        .put("title", "OntoPlato Ontology Query API")
        .put("version", version)
        .put("description", "Send a credential for an active member of the target domain. "
            + "Query results reflect the caller's permissions.");
    document.putArray("servers").addObject().put("url", "../../")
        .put("description", "This instance's gateway, including any deployment prefix");
    var security = document.putArray("security");
    security.addObject().putArray("ApiKey");
    security.addObject().putArray("LoginToken");

    var paths = document.putObject("paths");
    var handlers = Arrays.stream(OntologyQueryController.class.getDeclaredMethods())
        .filter(method -> method.isAnnotationPresent(Operation.class))
        .sorted(Comparator.comparing(OntologyQueryOpenApi::route))
        .toList();
    for (Method handler : handlers) {
      var operation = handler.getAnnotation(Operation.class);
      boolean get = handler.isAnnotationPresent(GetMapping.class);
      var route = paths.putObject(GATEWAY_PREFIX + route(handler)).putObject(get ? "get" : "post");
      route.put("operationId", handler.getName()).put("summary", operation.summary());
      if (!get) {
        var request = operation.requestBody();
        var body = route.putObject("requestBody").put("required", request.required());
        addContent(body, request.content()[0]);
      }
      var responses = route.putObject("responses");
      for (var response : operation.responses()) {
        var status = responses.putObject(response.responseCode()).put("description", response.description());
        addContent(status, response.content()[0]);
      }
      if (!get) responseRef(responses, "400", "InvalidInput");
      responseRef(responses, "401", "Unauthenticated");
      responseRef(responses, "403", "Forbidden");
      responseRef(responses, "default", "QueryFailure");
    }

    var components = document.putObject("components");
    var schemes = components.putObject("securitySchemes");
    headerCredential(schemes, "ApiKey", "X-API-Key");
    headerCredential(schemes, "LoginToken", "tk");
    var schemas = (ObjectNode) JSON.readTree(OntologyQuerySchemas.JSON_SCHEMAS);
    ((ObjectNode) schemas.at("/DslRequest/externalDocs")).put("url", dslDocumentationUrl(version));
    components.set("schemas", schemas);
    var errors = components.putObject("responses");
    error(errors, "InvalidInput", "Invalid query parameters");
    error(errors, "Unauthenticated", "Missing or invalid credentials");
    error(errors, "Forbidden", "The current identity lacks permission");
    error(errors, "QueryFailure", "Query rejected or failed in the data engine");
    return document;
  }

  private static String dslDocumentationUrl(String version) {
    String buildTag = System.getenv("ONTOMATO_QUERY_DOCS_TAG");
    String ref = buildTag != null && !buildTag.isBlank() ? buildTag
        : version.endsWith("-dev") ? "develop" : "v" + version;
    return "https://github.com/ontomato-ai/OntoPlato/blob/" + ref
        + "/skills/en/ontoplato-query/SKILL.md#ontology-dsl-specification";
  }

  private static String route(Method handler) {
    var get = handler.getAnnotation(GetMapping.class);
    return get != null ? get.value()[0] : handler.getAnnotation(PostMapping.class).value()[0];
  }

  private static void addContent(ObjectNode body, Content content) {
    body.putObject("content").putObject(content.mediaType()).putObject("schema")
        .put("$ref", content.schema().ref());
  }

  private static void headerCredential(ObjectNode schemes, String name, String header) {
    schemes.putObject(name).put("type", "apiKey").put("in", "header").put("name", header);
  }

  private static void responseRef(ObjectNode responses, String code, String component) {
    responses.putObject(code).put("$ref", "#/components/responses/" + component);
  }

  private static void error(ObjectNode errors, String name, String description) {
    errors.putObject(name).put("description", description)
        .putObject("content").putObject("application/json").putObject("schema")
        .put("$ref", "#/components/schemas/QueryError");
  }
}
