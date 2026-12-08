package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSONObject;
import com.sun.net.httpserver.HttpServer;
import java.net.InetSocketAddress;
import java.net.http.HttpClient;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.Test;
import org.springframework.boot.test.util.TestPropertyValues;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

class PraxisLedgerConnectionServiceTest {

  @Test
  void springCanConstructTheServiceFromItsConfiguredConstructor() {
    try (AnnotationConfigApplicationContext context = new AnnotationConfigApplicationContext()) {
      TestPropertyValues.of(
          "ONTOPRAXIS_BASE_URL=http://praxis:18600",
          "ONTOPRAXIS_ADMIN_TOKEN=test-token",
          "POSTGRES_HOST=postgres",
          "POSTGRES_PORT=5432").applyTo(context);
      context.register(PraxisLedgerConnectionService.class);
      context.refresh();
      assertEquals(
          PraxisLedgerConnectionService.class,
          context.getBean(PraxisLedgerConnectionService.class).getClass());
    }
  }

  @Test
  void resolvesTheBuiltInLedgerUsingTheInternalAdminChannel() throws Exception {
    AtomicReference<String> path = new AtomicReference<>();
    AtomicReference<String> token = new AtomicReference<>();
    HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext("/", exchange -> {
      path.set(exchange.getRequestURI().getRawPath());
      token.set(exchange.getRequestHeaders().getFirst("x-ontopraxis-admin-token"));
      byte[] body = """
          {"domainId":"domain/a","schemaName":"ledger_domain_a","database":"data_agent",
           "readerRole":"ontopraxis_reader_domain_a","readerPassword":"reader-secret"}
          """.getBytes(StandardCharsets.UTF_8);
      exchange.getResponseHeaders().add("content-type", "application/json");
      exchange.sendResponseHeaders(200, body.length);
      exchange.getResponseBody().write(body);
      exchange.close();
    });
    server.start();
    try {
      String base = "http://127.0.0.1:" + server.getAddress().getPort();
      PraxisLedgerConnectionService service = new PraxisLedgerConnectionService(
          base, "admin-token", "postgres", "5432", HttpClient.newHttpClient());

      JSONObject ledger = service.connection("domain/a");

      assertEquals("/internal/domains/domain%2Fa/reader-connection", path.get());
      assertEquals("admin-token", token.get());
      assertEquals("postgresql", ledger.getString("adapterType"));
      assertTrue(ledger.getBooleanValue("readOnly"));
      assertEquals("ledger_domain_a", ledger.getString("schemaName"));
      JSONObject connection = ledger.getJSONObject("connection");
      assertEquals(
          "jdbc:postgresql://postgres:5432/data_agent?currentSchema=ledger_domain_a",
          connection.getString("url"));
      assertEquals("ontopraxis_reader_domain_a", connection.getString("user"));
      assertEquals("reader-secret", connection.getString("password"));
    } finally {
      server.stop(0);
    }
  }
}
