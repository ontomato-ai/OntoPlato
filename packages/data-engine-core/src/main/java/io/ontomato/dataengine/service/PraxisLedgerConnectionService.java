package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.regex.Pattern;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Service;

/**
 * Resolves the built-in Praxis ledger connection for the current domain.
 *
 * <p>The reader password never belongs in a skill package or an operator-facing
 * configuration file. Praxis returns it only to the data engine over the internal
 * service channel, authenticated by the shared Praxis admin token.</p>
 */
@Service
public class PraxisLedgerConnectionService {

  private static final Pattern HOST =
      Pattern.compile("[A-Za-z0-9._:\\[\\]-]+");
  private static final Pattern PORT = Pattern.compile("\\d{1,5}");
  private static final Pattern DATABASE =
      Pattern.compile("[A-Za-z0-9_.-]+");
  private static final Pattern SCHEMA =
      Pattern.compile("ledger_[A-Za-z0-9_]+");

  private final String baseUrl;
  private final String adminToken;
  private final String postgresHost;
  private final String postgresPort;
  private final HttpClient http;

  @Autowired
  public PraxisLedgerConnectionService(
      @Value("${ONTOPRAXIS_BASE_URL:}") String baseUrl,
      @Value("${ONTOPRAXIS_ADMIN_TOKEN:}") String adminToken,
      @Value("${POSTGRES_HOST:postgres}") String postgresHost,
      @Value("${POSTGRES_PORT:5432}") String postgresPort) {
    this(baseUrl, adminToken, postgresHost, postgresPort, HttpClient.newBuilder()
        .connectTimeout(Duration.ofSeconds(5))
        .build());
  }

  PraxisLedgerConnectionService(
      String baseUrl,
      String adminToken,
      String postgresHost,
      String postgresPort,
      HttpClient http) {
    this.baseUrl = trim(baseUrl);
    this.adminToken = trim(adminToken);
    this.postgresHost = trim(postgresHost);
    this.postgresPort = trim(postgresPort);
    this.http = http;
  }

  public JSONObject connection(String domainId) {
    if (baseUrl == null || adminToken == null) {
      throw new IllegalStateException("Built-in Praxis ledger resolution is not configured");
    }
    if (domainId == null || domainId.isBlank()) {
      throw new IllegalArgumentException("domainId is required");
    }
    if (!HOST.matcher(postgresHost).matches()) {
      throw new IllegalStateException("POSTGRES_HOST is not a safe JDBC host");
    }
    if (!PORT.matcher(postgresPort).matches()) {
      throw new IllegalStateException("POSTGRES_PORT is not a valid TCP port");
    }

    HttpResponse<String> response;
    try {
      response = http.send(
          buildRequest(baseUrl, adminToken, domainId),
          HttpResponse.BodyHandlers.ofString());
    } catch (InterruptedException interrupted) {
      Thread.currentThread().interrupt();
      throw new IllegalStateException("Praxis reader connection request was interrupted", interrupted);
    } catch (Exception error) {
      throw new IllegalStateException(
          "Praxis reader connection request failed: " + error.getMessage(), error);
    }

    String body = response.body() == null ? "" : response.body();
    if (response.statusCode() < 200 || response.statusCode() >= 300) {
      throw new IllegalStateException(
          "Praxis reader connection failed: HTTP " + response.statusCode() + " " + abbreviate(body));
    }
    JSONObject resolved;
    try {
      resolved = JSON.parseObject(body);
    } catch (RuntimeException error) {
      throw new IllegalStateException("Praxis reader connection returned invalid JSON", error);
    }
    String returnedDomain = required(resolved, "domainId");
    String database = required(resolved, "database");
    String schema = required(resolved, "schemaName");
    String readerRole = required(resolved, "readerRole");
    String readerPassword = required(resolved, "readerPassword");
    if (!domainId.equals(returnedDomain)) {
      throw new IllegalStateException("Praxis returned reader credentials for a different domain");
    }
    if (!DATABASE.matcher(database).matches()) {
      throw new IllegalStateException("Praxis returned an unsafe database name");
    }
    if (!SCHEMA.matcher(schema).matches()) {
      throw new IllegalStateException("Praxis returned an unsafe ledger schema name");
    }

    String jdbcUrl = "jdbc:postgresql://" + postgresHost + ":" + postgresPort + "/"
        + database + "?currentSchema=" + schema;
    JSONObject connection = new JSONObject();
    connection.put("url", jdbcUrl);
    connection.put("user", readerRole);
    connection.put("password", readerPassword);

    JSONObject ledger = new JSONObject();
    ledger.put("id", "ledger");
    ledger.put("label", "Praxis 账本（内置只读）");
    ledger.put("adapterType", "postgresql");
    ledger.put("readOnly", true);
    ledger.put("connection", connection);
    ledger.put("domainId", returnedDomain);
    ledger.put("schemaName", schema);
    return ledger;
  }

  HttpRequest buildRequest(String base, String token, String domainId) {
    String encodedDomain =
        URLEncoder.encode(domainId, StandardCharsets.UTF_8).replace("+", "%20");
    return HttpRequest.newBuilder(
            URI.create(trimSlash(base) + "/internal/domains/" + encodedDomain
                + "/reader-connection"))
        .timeout(Duration.ofSeconds(15))
        .header("accept", "application/json")
        .header("x-ontopraxis-admin-token", token)
        .GET()
        .build();
  }

  private static String required(JSONObject object, String field) {
    String value = object == null ? null : object.getString(field);
    if (value == null || value.isBlank()) {
      throw new IllegalStateException(
          "Praxis reader connection is missing " + field);
    }
    return value.trim();
  }

  private static String trimSlash(String value) {
    return value == null ? "" : value.replaceAll("/+$", "");
  }

  private static String trim(String value) {
    return value == null || value.isBlank() ? null : value.trim();
  }

  private static String abbreviate(String value) {
    return value.length() <= 500 ? value : value.substring(0, 500);
  }
}
