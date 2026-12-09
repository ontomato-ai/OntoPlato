import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.sun.net.httpserver.HttpServer;
import io.ontomato.dataengine.controller.OntologyQueryController;
import io.ontomato.dataengine.dataAdapter.SecretCipher;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.PythonExecuteService;
import io.ontomato.dataengine.service.QueryGrantService;
import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.sql.DriverManager;
import java.time.Duration;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.atomic.AtomicInteger;
import org.springframework.beans.factory.support.AbstractBeanDefinition;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.WebApplicationType;
import org.springframework.boot.web.servlet.context.ServletWebServerApplicationContext;

/**
 * Shared full-application startup probe. Run in a child JVM with production classes and test
 * libraries.
 */
class StartupContextProbe {
  public static void main(String[] args) {
    int status = 1;
    try {
      check(args);
      status = 0;
    } catch (Throwable error) {
      error.printStackTrace();
    }
    // Legacy maintenance threads do not stop with the Spring context. Contain them in this JVM.
    System.exit(status);
  }

  private static void check(String[] args) throws Exception {
    URI source = URI.create(System.getenv("STARTUP_TEST_DATABASE_URL"));
    if (!java.util.Set.of("localhost", "127.0.0.1", "[::1]").contains(source.getHost()))
      throw new IllegalArgumentException(
          "Startup checks require a disposable local PostgreSQL server");
    String[] account = source.getUserInfo().split(":", 2);
    String server = "jdbc:postgresql://" + source.getHost() + ":" + source.getPort();
    String database = "startup_" + UUID.randomUUID().toString().replace("-", "");
    HttpServer runtime = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
    AtomicInteger publications = new AtomicInteger();
    runtime.createContext(
        "/v1/skills",
        exchange -> {
          JSONObject pkg = JSON.parseObject(exchange.getRequestBody().readAllBytes());
          publications.incrementAndGet();
          byte[] body = JSONObject.of("skill", pkg.get("skill"), "digest", "a".repeat(64),
              "description", "Fixture skill").toJSONString().getBytes(java.nio.charset.StandardCharsets.UTF_8);
          exchange.sendResponseHeaders(201, body.length);
          exchange.getResponseBody().write(body);
          exchange.close();
        });
    runtime.start();
    try (var admin =
            DriverManager.getConnection(server + source.getPath(), account[0], account[1]);
        var statement = admin.createStatement()) {
      statement.execute("CREATE DATABASE " + database);
      try {
        SpringApplication application =
            new SpringApplication(Class.forName("io.ontomato.dataengine.RAGMain"));
        application.setWebApplicationType(WebApplicationType.SERVLET);
        application.setLazyInitialization(false);
        application.setAllowCircularReferences(false);
        application.addInitializers(
            context ->
                context.addBeanFactoryPostProcessor(
                    factory -> {
                      // Test-only constructor selection for the known unrelated SecretCipher
                      // annotation defect.
                      // The actual cipher instance and its dependencies are retained, not mocked or
                      // made lazy.
                      ((AbstractBeanDefinition) factory.getBeanDefinition("secretCipher"))
                          .setInstanceSupplier(() -> new SecretCipher(context.getEnvironment()));
                      if (args.length == 4) {
                        try {
                          Class<?> externalType = Class.forName(args[3]);
                          ((AbstractBeanDefinition) factory.getBeanDefinition(args[2]))
                              .setInstanceSupplier(() -> org.mockito.Mockito.mock(externalType));
                        } catch (ClassNotFoundException error) {
                          throw new IllegalStateException(error);
                        }
                      }
                    }));
        application.setDefaultProperties(Map.of("logging.level.root", "WARN"));
        try (var context =
            (ServletWebServerApplicationContext)
                application.run(
                    "--spring.config.location=optional:classpath:/startup-test-no-site-config.yml",
                    "--spring.main.allow-circular-references=false",
                    "--spring.main.lazy-initialization=false",
                    "--server.address=127.0.0.1",
                    "--server.port=0",
                    "--ontomato.data-engine.jdbc.url=" + server + "/" + database,
                    "--ontomato.data-engine.jdbc.username=" + account[0],
                    "--ontomato.data-engine.jdbc.password=" + account[1],
                    "--ontomato.data-engine.data-adapter=postgresql",
                    "--ontomato.data-engine.node-id=startup-fixture",
                    "--ONTOMATO_MODEL_RUNTIME_TOKEN=startup-model-fixture",
                    "--ONTOMATO_QUERY_SIGNING_KEY=startup-signing-fixture",
                    "--ONTOMATO_QUERY_SERVICE_TOKEN=startup-query-fixture",
                    "--AGENT_RUNTIME_ONTOLOGY_TOKEN=startup-runtime-fixture",
                    "--SA_TOKEN_JWT_SECRET=startup-jwt-fixture",
                    "--ONTOMATO_AUTH_SALT=startup-auth-salt-fixture",
                    "--ONTOMATO_INITIAL_SUPER_ADMIN_PASSWORD=startup-superadmin-fixture",
                    "--AGENT_RUNTIME_URL=http://127.0.0.1:" + runtime.getAddress().getPort())) {
          if (context.getEnvironment().getActiveProfiles().length != 0)
            throw new AssertionError(
                "The startup check must not change the edition with a profile");
          if (context.getDefaultListableBeanFactory().isAllowCircularReferences())
            throw new AssertionError("Circular references must remain disabled");
          Object identity = context.getBean(SaTokenIdentityService.class),
              permissions = context.getBean(UserPermissionSvc.class);
          if (!Class.forName(args[0]).isInstance(identity)
              || !Class.forName(args[1]).isInstance(permissions))
            throw new AssertionError("Wrong edition identity/permission implementation");
          for (Object bean :
              new Object[] {
                identity,
                permissions,
                context.getBean(QueryGrantService.class),
                context.getBean(PythonExecuteService.class),
                context.getBean(OntologyQueryController.class)
              })
            if (org.mockito.Mockito.mockingDetails(bean).isMock())
              throw new AssertionError("Application dependency was mocked: " + bean.getClass());
          for (int i = 0; i < 100 && publications.get() == 0; i++) Thread.sleep(20);
          if (publications.get() == 0)
            throw new AssertionError("ApplicationReadyEvent did not publish the ontology skill");
          int port = context.getWebServer().getPort();
          var response =
              HttpClient.newHttpClient()
                  .send(
                      HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + port + "/health"))
                          .timeout(Duration.ofSeconds(5))
                          .build(),
                      HttpResponse.BodyHandlers.ofString());
          if (response.statusCode() != 200)
            throw new AssertionError(
                "Health HTTP " + response.statusCode() + ": " + response.body());
          if (java.util.Arrays.asList(args).contains("--verify-episteme"))
            verifyEpisteme(port, context);
          System.out.println(
              "FULL_CONTEXT_STARTED identity="
                  + identity.getClass().getName()
                  + " permissions="
                  + permissions.getClass().getName()
                  + " beans="
                  + context.getBeanDefinitionCount()
                  + " health=200");
        }
      } finally {
        statement.execute("DROP DATABASE IF EXISTS " + database + " WITH (FORCE)");
      }
    } finally {
      runtime.stop(0);
    }
  }
  /** Exercise fresh-domain installation through the real HTTP, identity and authorization stack. */
  private static void verifyEpisteme(int port, ServletWebServerApplicationContext context) throws Exception {
    String root = "http://127.0.0.1:" + port;
    String platformToken = login(root, "superAdmin", "startup-superadmin-fixture", null);
    var created = request(root, "/domain/create", platformToken, JSONObject.of(
        "domainName", "Knowledge bootstrap fixture", "domainDesc", "",
        "adminLoginCode", "knowledge-fixture-admin", "adminPassword",
        io.ontomato.dataengine.core.utils.UserEncryptUtil.encrypt("knowledge-fixture-password")));
    if (!Boolean.TRUE.equals(created.getBoolean("success")))
      throw new AssertionError("Domain bootstrap failed: " + created);
    String domain = created.getJSONObject("data").getString("id");
    String token = login(root, "knowledge-fixture-admin", "knowledge-fixture-password", domain);
    var navigation = request(root, "/platform/applications?purpose=navigation", token, null);
    if (!navigation.toJSONString().contains("\"id\":\"episteme\""))
      throw new AssertionError("Built-in knowledge application is absent: " + navigation);
    var capabilities = request(root, "/episteme/capabilities", token, null);
    for (String operation : java.util.List.of("save-space", "register", "publish", "save-term"))
      if (!capabilities.containsKey(operation))
        throw new AssertionError("Missing administrator operation " + operation + ": " + capabilities);
    var spaces = requestArray(root, "/episteme/query", token, JSONObject.of("kind", "space"));
    if (spaces.size() != 1 || spaces.getJSONObject(0).getString("owner_id") == null)
      throw new AssertionError("Default knowledge space is unreadable: " + spaces);
    // Startup reconciliation has no request identity and must preserve the installed space and grants.
    context.getBean(io.ontomato.dataengine.episteme.EpistemeStartupReconciler.class).initializeDomain(domain);
    if (!spaces.equals(requestArray(root, "/episteme/query", token, JSONObject.of("kind", "space"))))
      throw new AssertionError("Reconciliation changed the knowledge space");
    // Simulate an existing domain with no installed storage; startup must install without a session.
    context.getBean(org.springframework.jdbc.core.JdbcTemplate.class).execute("DROP SCHEMA \""
        + io.ontomato.dataengine.episteme.EpistemeSchema.schema(domain) + "\" CASCADE");
    context.getBean(io.ontomato.dataengine.episteme.EpistemeStartupReconciler.class).initializeDomain(domain);
    var restored = requestArray(root, "/episteme/query", token, JSONObject.of("kind", "space"));
    if (restored.size() != 1 || !spaces.getJSONObject(0).getString("owner_id")
        .equals(restored.getJSONObject(0).getString("owner_id")))
      throw new AssertionError("Startup bootstrap did not restore an administrator-owned space");
    System.out.println("EPISTEME_BOOTSTRAP_VERIFIED navigation=visible administrator=authorized spaces=1 startup=installed");
  }

  private static String login(String root, String code, String password, String domain) throws Exception {
    var result = request(root, "/sso/doLogin", null, JSONObject.of("loginCode",
        io.ontomato.dataengine.core.utils.UserEncryptUtil.encrypt(code), "password",
        io.ontomato.dataengine.core.utils.UserEncryptUtil.encrypt(password), "domainId", domain));
    String token = result.getJSONObject("data") == null ? null : result.getJSONObject("data").getString("tk");
    if (token == null) throw new AssertionError("Fixture login failed: " + result);
    return token;
  }

  private static JSONObject request(String root, String path, String token, JSONObject body) throws Exception {
    return JSON.parseObject(http(root, path, token, body));
  }

  private static com.alibaba.fastjson2.JSONArray requestArray(String root, String path, String token, JSONObject body) throws Exception {
    return JSON.parseArray(http(root, path, token, body));
  }

  private static String http(String root, String path, String token, JSONObject body) throws Exception {
    var request = HttpRequest.newBuilder(URI.create(root + path)).timeout(Duration.ofSeconds(20));
    if (token != null) request.header(cn.dev33.satoken.SaManager.getConfig().getTokenName(), token);
    if (body != null) request.header("Content-Type", "application/json")
        .POST(HttpRequest.BodyPublishers.ofString(body.toJSONString()));
    var response = HttpClient.newHttpClient().send(request.build(), HttpResponse.BodyHandlers.ofString());
    if (response.statusCode() != 200)
      throw new AssertionError(path + " returned HTTP " + response.statusCode() + ": " + response.body());
    return response.body();
  }

}
