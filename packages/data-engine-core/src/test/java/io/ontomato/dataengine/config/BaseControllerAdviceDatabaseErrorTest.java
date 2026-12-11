package io.ontomato.dataengine.config;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.applications.ApplicationErrors;
import io.ontomato.dataengine.controller.OntologyAgentErrors;
import io.ontomato.dataengine.controller.OntologyQueryErrors;
import io.ontomato.dataengine.core.exception.CoreException;
import io.ontomato.dataengine.logging.ServiceLogContext;
import java.sql.SQLException;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.jdbc.BadSqlGrammarException;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

class BaseControllerAdviceDatabaseErrorTest {

  private static final String SQL_SNIPPET =
      "INSERT INTO business_knowledge (id, title, content) VALUES (?, ?, ?)";
  private static final String PG_ERROR =
      "ERROR: value too long for type character varying(500) in relation \"business_knowledge\"";

  @RestController
  static class FailingController {
    @GetMapping("/test/data-access")
    String dataAccess() {
      throw new DataIntegrityViolationException(
          "PreparedStatementCallback; SQL [" + SQL_SNIPPET + "]; " + PG_ERROR,
          new SQLException(PG_ERROR, "22001"));
    }

    @GetMapping("/test/nested-sql")
    String nestedSql() {
      throw new IllegalStateException(
          "Failed to query table business_knowledge",
          new BadSqlGrammarException("query", "SELECT id, secret_col FROM business_knowledge", new SQLException(PG_ERROR, "42601")));
    }

    @GetMapping("/test/core-wrapped-sql")
    String coreWrappedSql() {
      throw new CoreException("Update failed", new SQLException(PG_ERROR, "22001"));
    }
  }

  private MockMvc mvc() {
    return MockMvcBuilders.standaloneSetup(new FailingController())
        .setControllerAdvice(new BaseControllerAdvice())
        .setMessageConverters(new MappingJackson2HttpMessageConverter())
        .build();
  }

  @Test
  void dataAccessExceptionReturns500DatabaseErrorWithCorrelationIdAndNoSqlLeak() throws Exception {
    try (var ignored = ServiceLogContext.open(Map.of("correlationId", "corr-db-1"))) {
      var body = mvc().perform(get("/test/data-access"))
          .andExpect(status().isInternalServerError())
          .andExpect(jsonPath("$.code").value("DATABASE_ERROR"))
          .andExpect(jsonPath("$.correlationId").value("corr-db-1"))
          .andReturn().getResponse().getContentAsString();
      assertSanitizedBody(body, Set.of("code", "correlationId"));
    }
  }

  @Test
  void nestedSqlExceptionReturns500DatabaseErrorWithoutLeakingSqlOrTableSchema() throws Exception {
    var body = mvc().perform(get("/test/nested-sql").header("X-Correlation-Id", "corr-db-2"))
        .andExpect(status().isInternalServerError())
        .andExpect(jsonPath("$.code").value("DATABASE_ERROR"))
        .andExpect(jsonPath("$.correlationId").value("corr-db-2"))
        .andReturn().getResponse().getContentAsString();
    assertSanitizedBody(body, Set.of("code", "correlationId"));
  }

  @Test
  void coreExceptionWrappingSqlExceptionAlsoReturns500DatabaseErrorWithoutSqlLeak() throws Exception {
    var body = mvc().perform(get("/test/core-wrapped-sql"))
        .andExpect(status().isInternalServerError())
        .andExpect(jsonPath("$.code").value("DATABASE_ERROR"))
        .andReturn().getResponse().getContentAsString();
    assertSanitizedBody(body, Set.of("code"));
  }

  @Test
  void scopedControllerAdvicesSanitizeDatabaseExceptionsToDatabaseError() {
    var request = new MockHttpServletRequest("POST", "/ontology/query/knowledge/search");
    request.addHeader("X-Correlation-Id", "corr-scoped-1");
    var exception = new RuntimeException("query failed", new SQLException(PG_ERROR, "22001"));

    var queryResponse = new OntologyQueryErrors().failure(exception, request);
    assertEquals(500, queryResponse.getStatusCode().value());
    assertSanitizedBody(JSON.toJSONString(queryResponse.getBody()), Set.of("code", "correlationId"));

    var agentResponse = new OntologyAgentErrors((language, key) -> key).failure(exception, request);
    assertEquals(500, agentResponse.getStatusCode().value());
    assertSanitizedBody(JSON.toJSONString(agentResponse.getBody()), Set.of("code", "correlationId"));

    var appResponse = new ApplicationErrors().error(exception, request);
    assertEquals(500, appResponse.getStatusCode().value());
    assertSanitizedBody(JSON.toJSONString(appResponse.getBody()), Set.of("code", "correlationId"));
  }

  private static void assertSanitizedBody(String rawBody, Set<String> expectedKeys) {
    var parsed = JSON.parseObject(rawBody);
    assertEquals(expectedKeys, parsed.keySet());
    assertEquals("DATABASE_ERROR", parsed.getString("code"));
    assertNull(parsed.get("message"));
    assertNull(parsed.get("detail"));
    assertFalse(rawBody.contains("INSERT INTO"));
    assertFalse(rawBody.contains("SELECT"));
    assertFalse(rawBody.contains("business_knowledge"));
    assertFalse(rawBody.contains("character varying"));
    assertFalse(rawBody.contains("secret_col"));
    assertFalse(rawBody.contains("PreparedStatementCallback"));
  }
}
