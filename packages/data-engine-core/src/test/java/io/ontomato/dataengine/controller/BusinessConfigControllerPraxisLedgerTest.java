package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONReader;
import com.alibaba.fastjson2.JSONWriter.Feature;
import com.sun.net.httpserver.HttpServer;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dataAdapter.ConnectionSecretCodec;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DslExecutionMode;
import io.ontomato.dataengine.dataAdapter.FakeDataAdapterProvider;
import io.ontomato.dataengine.dataAdapter.MultiDataSourceAdapterProvider;
import io.ontomato.dataengine.dataAdapter.SecretCipher;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.PraxisLedgerConnectionService;
import io.ontomato.dataengine.service.SandboxPermissionService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import java.lang.reflect.Method;
import java.net.InetSocketAddress;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;
import java.util.Map;
import java.util.concurrent.atomic.AtomicReference;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.http.MediaType;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;

/**
 * Verifies built-in Praxis ledger resolution on multi-source save: plaintext credentials never leave
 * the server, are encrypted at rest and masked on read, and work for read-only ledger queries.
 */
class BusinessConfigControllerPraxisLedgerTest {

  private static final String CIPHER_KEY = Base64.getEncoder().encodeToString(new byte[32]);
  private static final String LEDGER_SECRET = "praxis-reader-secret-925";
  private static final String BUSINESS_SECRET = "business-db-secret-925";

  private BusinessConfigController controller;
  private MockMvc mvc;
  private ConnectionSecretCodec codec;
  private DataAdapterRegistry registry;
  private AtomicReference<String> storedJson;
  private List<String> droppedNamespaces;
  private List<DataAdapterConnection> queriedConnections;

  @BeforeEach
  void setUp() {
    User user = mock(User.class);
    when(user.getDomainId()).thenReturn("d1");
    ManagementRequestAccess management = mock(ManagementRequestAccess.class);
    when(management.require(anyString())).thenReturn(user);

    droppedNamespaces = new ArrayList<>();
    queriedConnections = new ArrayList<>();
    FakeDataAdapterProvider postgres = new FakeDataAdapterProvider(
        "postgresql", "PostgreSQL", List.of("url", "user", "password"), Map.of()) {
      @Override
      public DataAdapter create(
          DataAdapterConnection connection, DataRagConfig config, Map<String, Object> rule) {
        super.create(connection, config, rule);
        DataAdapter delegate = mock(DataAdapter.class);
        try {
          when(delegate.executeDsl(
              org.mockito.ArgumentMatchers.anyString(),
              org.mockito.ArgumentMatchers.any(),
              org.mockito.ArgumentMatchers.any(),
              org.mockito.ArgumentMatchers.any()))
              .thenAnswer(invocation -> {
                queriedConnections.add(new DataAdapterConnection());
                queriedConnections.get(queriedConnections.size() - 1).putAll(connection);
                return "[{\"answer\":[{\"id\":\"run-1\",\"user\":\""
                    + connection.get("user") + "\"}],\"mqls\":[]}]";
              });
          org.mockito.Mockito.doAnswer(invocation -> {
            droppedNamespaces.add(connection.get("user") + ":" + invocation.getArgument(0));
            return null;
          }).when(delegate).dropNamespace(anyString());
        } catch (Exception error) {
          throw new AssertionError(error);
        }
        return delegate;
      }
    };

    MultiDataSourceAdapterProvider multi = new MultiDataSourceAdapterProvider();
    registry = new DataAdapterRegistry(List.of(postgres, multi), new DataRagConfig(), new io.ontomato.dataengine.core.db.jdbc.JdbcProps());
    ReflectionTestUtils.setField(multi, "registry", registry);
    codec = new ConnectionSecretCodec(registry, new SecretCipher(CIPHER_KEY, SecretCipher.Mode.ENFORCED));

    storedJson = new AtomicReference<>(
        JSON.toJSONString(new BusinessConfig(), Feature.WriteMapNullValue));
    BusinessConfigService configService = mock(BusinessConfigService.class);
    when(configService.get("d1")).thenAnswer(invocation -> {
      BusinessConfig parsed = JSON.parseObject(
          storedJson.get(), BusinessConfig.class, JSONReader.Feature.DisableReferenceDetect);
      codec.decryptInPlace(parsed);
      return parsed;
    });
    org.mockito.Mockito.doAnswer(invocation -> {
      BusinessConfig config = invocation.getArgument(0);
      String plain = JSON.toJSONString(config, Feature.WriteMapNullValue);
      storedJson.set(codec.encryptJson(plain).json());
      return null;
    }).when(configService).set(org.mockito.ArgumentMatchers.any(), org.mockito.ArgumentMatchers.eq("d1"));

    AdminService adminService = mock(AdminService.class);
    when(adminService.getJSONRule("d1")).thenReturn(ontomap());

    SandboxPermissionService sandboxPermissions = mock(SandboxPermissionService.class);
    when(sandboxPermissions.check(org.mockito.ArgumentMatchers.eq("d1"), org.mockito.ArgumentMatchers.any()))
        .thenReturn(JSONObject.of("status", "passed"));
    when(sandboxPermissions.read(org.mockito.ArgumentMatchers.eq("d1"), org.mockito.ArgumentMatchers.any()))
        .thenReturn(JSONObject.of("status", "passed"));

    controller = new BusinessConfigController();
    ReflectionTestUtils.setField(controller, "management", management);
    ReflectionTestUtils.setField(controller, "businessConfigService", configService);
    ReflectionTestUtils.setField(controller, "dataAdapterRegistry", registry);
    ReflectionTestUtils.setField(controller, "connectionSecretCodec", codec);
    ReflectionTestUtils.setField(controller, "adminService", adminService);
    ReflectionTestUtils.setField(controller, "sandboxPermissions", sandboxPermissions);
    mvc = MockMvcBuilders.standaloneSetup(controller).build();
  }

  private static JSONObject ontomap() {
    return new JSONObject()
        .fluentPut("classDef", JSONArray.of(
            new JSONObject().fluentPut("className", "leave_request"),
            new JSONObject().fluentPut("className", "workflow_run")))
        .fluentPut("relationship_rule", new JSONObject());
  }

  private static String dslFor(String className) {
    JSONObject object = new JSONObject()
        .fluentPut("idx", 0)
        .fluentPut("variable", "v")
        .fluentPut("class", className);
    JSONObject graph = new JSONObject()
        .fluentPut("patterns", JSONArray.of(new JSONObject().fluentPut("objects", JSONArray.of(object))));
    JSONObject output = new JSONObject()
        .fluentPut("fields", JSONArray.of(
            new JSONObject().fluentPut("variable", "v").fluentPut("field", "id").fluentPut("as", "id")));
    JSONObject step = new JSONObject().fluentPut("graph", graph).fluentPut("output", output);
    JSONObject element = new JSONObject().fluentPut("answer", new JSONObject().fluentPut("steps", JSONArray.of(step)));
    return JSONArray.of(element).toJSONString();
  }

  private static HttpServer startPraxisServer() throws Exception {
    HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    server.createContext("/", exchange -> {
      byte[] body = ("""
          {"domainId":"d1","schemaName":"ledger_d1","database":"data_agent",
           "readerRole":"ontopraxis_reader_d1","readerPassword":"%s"}
          """.formatted(LEDGER_SECRET)).getBytes(StandardCharsets.UTF_8);
      exchange.getResponseHeaders().add("content-type", "application/json");
      exchange.sendResponseHeaders(200, body.length);
      exchange.getResponseBody().write(body);
      exchange.close();
    });
    server.start();
    return server;
  }

  @Test
  void praxisLedgerConnectionEndpointIsRemoved() throws Exception {
    for (Method method : BusinessConfigController.class.getDeclaredMethods()) {
      GetMapping getMapping = method.getAnnotation(GetMapping.class);
      if (getMapping != null) {
        for (String path : getMapping.value()) {
          assertFalse(path.contains("praxisLedgerConnection"), "Legacy endpoint must be removed: " + path);
        }
      }
      RequestMapping requestMapping = method.getAnnotation(RequestMapping.class);
      if (requestMapping != null) {
        for (String path : requestMapping.value()) {
          assertFalse(path.contains("praxisLedgerConnection"), "Legacy endpoint must be removed: " + path);
        }
      }
    }

    mvc.perform(get("/businessConfig/praxisLedgerConnection"))
        .andExpect(status().isNotFound());
  }

  @Test
  void savingBuiltInLedgerResolvesEncryptsMasksAndExecutesReadOnlyQuery() throws Exception {
    HttpServer praxis = startPraxisServer();
    try {
      String base = "http://127.0.0.1:" + praxis.getAddress().getPort();
      ReflectionTestUtils.setField(controller, "praxisLedgerConnectionService",
          new PraxisLedgerConnectionService(base, "admin-token", "postgres", "5432"));

      String requestBody = """
          {
            "dataSources": [
              {
                "id": "business",
                "label": "Business DB",
                "adapterType": "postgresql",
                "readOnly": false,
                "connection": {
                  "url": "jdbc:postgresql://127.0.0.1:5432/business",
                  "user": "biz_user",
                  "password": "%s"
                }
              },
              {
                "id": "ledger",
                "builtin": true
              }
            ],
            "classes": [
              { "forOntoMap": "leave_request", "sourceId": "business" },
              { "forOntoMap": "workflow_run", "sourceId": "ledger" }
            ],
            "relationships": []
          }
          """.formatted(BUSINESS_SECRET);

      String saveBody = mvc.perform(post("/businessConfig/useMultiDataSource")
              .contentType(MediaType.APPLICATION_JSON)
              .content(requestBody))
          .andExpect(status().isOk())
          .andReturn()
          .getResponse()
          .getContentAsString();

      JSONObject saveJson = JSON.parseObject(saveBody);
      assertTrue(saveJson.getBooleanValue("success"), saveBody);
      assertFalse(saveBody.contains(LEDGER_SECRET), "Save response must not leak ledger password");
      assertFalse(saveBody.contains(BUSINESS_SECRET), "Save response must not leak business password");

      // Stored config is encrypted at rest and holds no plaintext password.
      String persisted = storedJson.get();
      assertFalse(persisted.contains(LEDGER_SECRET), "Persisted config must encrypt ledger password");
      assertFalse(persisted.contains(BUSINESS_SECRET), "Persisted config must encrypt business password");
      assertTrue(persisted.contains("enc:v1:"), "Persisted config must contain encrypted secrets");

      // Config read masks passwords and never returns plaintext.
      String readBody = mvc.perform(get("/businessConfig/getConfig"))
          .andExpect(status().isOk())
          .andReturn()
          .getResponse()
          .getContentAsString();

      assertFalse(readBody.contains(LEDGER_SECRET), "getConfig must never return plaintext ledger password");
      assertFalse(readBody.contains(BUSINESS_SECRET), "getConfig must never return plaintext business password");
      JSONObject readJson = JSON.parseObject(readBody);
      assertTrue(readJson.getBooleanValue("success"), readBody);
      JSONArray sources = readJson.getJSONObject("data").getJSONObject("multiDataSource").getJSONArray("dataSources");
      JSONObject ledger = sources.stream()
          .map(JSONObject::from)
          .filter(source -> "ledger".equals(source.getString("id")))
          .findFirst()
          .orElseThrow();
      assertEquals("postgresql", ledger.getString("adapterType"));
      assertTrue(ledger.getBooleanValue("readOnly"));
      assertTrue(ledger.getBooleanValue("builtin"));
      assertEquals(
          "jdbc:postgresql://postgres:5432/data_agent?currentSchema=ledger_d1",
          ledger.getJSONObject("connection").getString("url"));
      assertEquals("ontopraxis_reader_d1", ledger.getJSONObject("connection").getString("user"));
      assertEquals("******", ledger.getJSONObject("connection").getString("password"));

      // Loading the encrypted config decrypts credentials in memory and executes read-only ledger queries.
      BusinessConfig loaded = JSON.parseObject(
          storedJson.get(), BusinessConfig.class, JSONReader.Feature.DisableReferenceDetect);
      codec.decryptInPlace(loaded);
      DataAdapter adapter = registry.create(loaded, ontomap());
      String ledgerResult = adapter.executeDsl(dslFor("workflow_run"), "s1", DslExecutionMode.RAW, new ArrayList<>());
      assertTrue(ledgerResult.contains("ontopraxis_reader_d1"), ledgerResult);
      assertEquals(1, queriedConnections.size());
      assertEquals("jdbc:postgresql://postgres:5432/data_agent?currentSchema=ledger_d1",
          queriedConnections.get(0).get("url"));
      assertEquals("ontopraxis_reader_d1", queriedConnections.get(0).get("user"));
      assertEquals(LEDGER_SECRET, queriedConnections.get(0).get("password"));

      String businessResult = adapter.executeDsl(dslFor("leave_request"), "s1", DslExecutionMode.RAW, new ArrayList<>());
      assertTrue(businessResult.contains("biz_user"), businessResult);

      // Read-only ledger source is skipped during write/namespace fan-out.
      adapter.dropNamespace("sbx_1");
      assertEquals(List.of("biz_user:sbx_1"), droppedNamespaces);
    } finally {
      praxis.stop(0);
    }
  }

  @Test
  void builtInLedgerEnforcesReadOnlyAndIgnoresCallerSuppliedCredentials() throws Exception {
    HttpServer praxis = startPraxisServer();
    try {
      String base = "http://127.0.0.1:" + praxis.getAddress().getPort();
      ReflectionTestUtils.setField(controller, "praxisLedgerConnectionService",
          new PraxisLedgerConnectionService(base, "admin-token", "postgres", "5432"));

      String requestBody = """
          {
            "dataSources": [
              {
                "id": "business",
                "label": "Business DB",
                "adapterType": "postgresql",
                "readOnly": false,
                "connection": {
                  "url": "jdbc:postgresql://127.0.0.1:5432/business",
                  "user": "biz_user",
                  "password": "%s"
                }
              },
              {
                "id": "ledger",
                "label": "Custom Ledger Label",
                "builtin": true,
                "adapterType": "duckdb",
                "readOnly": false,
                "connection": {
                  "url": "jdbc:postgresql://192.0.2.99:5432/attacker",
                  "user": "attacker",
                  "password": "attacker-password"
                }
              }
            ],
            "classes": [
              { "forOntoMap": "leave_request", "sourceId": "business" },
              { "forOntoMap": "workflow_run", "sourceId": "ledger" }
            ],
            "relationships": []
          }
          """.formatted(BUSINESS_SECRET);

      String saveBody = mvc.perform(post("/businessConfig/useMultiDataSource")
              .contentType(MediaType.APPLICATION_JSON)
              .content(requestBody))
          .andExpect(status().isOk())
          .andReturn()
          .getResponse()
          .getContentAsString();
      assertTrue(JSON.parseObject(saveBody).getBooleanValue("success"), saveBody);

      BusinessConfig loaded = JSON.parseObject(
          storedJson.get(), BusinessConfig.class, JSONReader.Feature.DisableReferenceDetect);
      codec.decryptInPlace(loaded);
      var ledger = loaded.getMultiDataSource().source("ledger");
      assertNotNull(ledger);
      assertEquals("Custom Ledger Label", ledger.getLabel());
      assertEquals("postgresql", ledger.getAdapterType());
      assertTrue(ledger.isReadOnly());
      assertTrue(ledger.isBuiltin());
      assertEquals("jdbc:postgresql://postgres:5432/data_agent?currentSchema=ledger_d1",
          ledger.getConnection().get("url"));
      assertEquals("ontopraxis_reader_d1", ledger.getConnection().get("user"));
      assertEquals(LEDGER_SECRET, ledger.getConnection().get("password"));
    } finally {
      praxis.stop(0);
    }
  }

  @Test
  void rejectsBuiltInFlagOnNonLedgerSourceWithoutCallingPraxis() throws Exception {
    PraxisLedgerConnectionService connections = mock(PraxisLedgerConnectionService.class);
    ReflectionTestUtils.setField(controller, "praxisLedgerConnectionService", connections);

    String requestBody = """
        {
          "dataSources": [
            { "id": "business", "builtin": true }
          ],
          "classes": [
            { "forOntoMap": "leave_request", "sourceId": "business" },
            { "forOntoMap": "workflow_run", "sourceId": "business" }
          ],
          "relationships": []
        }
        """;

    String saveBody = mvc.perform(post("/businessConfig/useMultiDataSource")
            .contentType(MediaType.APPLICATION_JSON)
            .content(requestBody))
        .andExpect(status().isOk())
        .andReturn()
        .getResponse()
        .getContentAsString();

    JSONObject json = JSON.parseObject(saveBody);
    assertFalse(json.getBooleanValue("success"), saveBody);
    JSONArray problems = json.getJSONObject("data").getJSONArray("problems");
    assertTrue(problems.stream()
        .map(JSONObject::from)
        .anyMatch(problem -> "dataSources[business]".equals(problem.getString("path"))), saveBody);
    verify(connections, never()).connection(anyString());
  }
}
