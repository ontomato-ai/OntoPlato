package io.ontomato.dataengine.service.impl;

import io.ontomato.dataengine.controller.DomainController;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;

import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.config.SaTokenConfig;
import cn.dev33.satoken.dao.SaTokenDaoDefaultImpl;
import cn.dev33.satoken.filter.SaServletFilter;
import cn.dev33.satoken.spring.SaTokenContextForSpringInJakartaServlet;
import cn.dev33.satoken.strategy.SaStrategy;
import cn.dev33.satoken.stp.StpInterface;
import cn.dev33.satoken.stp.StpLogic;
import cn.dev33.satoken.stp.StpUtil;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.RAGMain;
import io.ontomato.dataengine.applications.ApplicationAccess;
import io.ontomato.dataengine.config.AuthExceptionAdvice;
import io.ontomato.dataengine.config.BaseConfiguration;
import io.ontomato.dataengine.config.AuthExceptionHandler;
import io.ontomato.dataengine.config.ManagementEndpointConfig;
import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.controller.QueryGrantFilter;
import io.ontomato.dataengine.core.db.jdbc.JdbcConfig;
import io.ontomato.dataengine.core.utils.AuthCrypto;
import io.ontomato.dataengine.openapi.OntologyQueryOpenApi;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.sys.impl.SuperAdminSeedImpl;
import io.ontomato.dataengine.service.identity.ScheduleIdentity;
import io.ontomato.dataengine.service.sys.impl.MemberAssignmentAuthority;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantQuery;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.impl.DomainSvcImpl;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.MemberIdentitySnapshotLookup;
import io.ontomato.dataengine.service.sys.impl.MemberOrganizationDirectory;
import io.ontomato.dataengine.service.sys.impl.MemberPermissionPolicyDirectory;
import io.ontomato.dataengine.service.sys.impl.MemberPlatformAccessQuery;
import io.ontomato.dataengine.service.sys.impl.SchemaPermissionServiceImpl;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectAttributeLookup;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.sys.impl.MemberWorkflowGrantSink;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.PresetAgentPolicies;
import io.ontomato.dataengine.service.authorization.PresetAgentRolePolicies;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.sys.impl.UserPermissionSvcImpl;
import io.ontomato.dataengine.service.sys.impl.UserSvcImpl;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.util.SpringBeanUtil;
import java.io.IOException;
import java.net.URL;
import java.net.URLClassLoader;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.support.AbstractBeanDefinition;
import org.springframework.boot.test.context.runner.WebApplicationContextRunner;
import org.springframework.context.annotation.Conditional;
import org.springframework.context.annotation.Primary;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerMapping;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;
import org.springframework.web.servlet.resource.ResourceHttpRequestHandler;
import org.springframework.web.util.ServletRequestPathUtils;

class DataEngineAccessBaselineTest {
    private static final String SNAPSHOT = "data-engine-endpoint-access.tsv";
    private static final String SERVICE_TOKEN = "ci-access-baseline-service-token";
    private static final Path DEFAULTS = Path.of("../../packages/data-engine-core/conf-defaults");

    // Controller-owned gates have no reflective metadata. Keep this inventory alongside the
    // executable filter and mapping snapshot. The controller and service tests exercise the local guards.
    private static final Set<String> SUPER_ADMIN_CONTROLLERS = Set.of(
            "DomainController", "FunctionExplanationBackfillController",
            "IdentityPluginAdminController");
    private static final Set<String> SERVICE_CONTROLLERS = Set.of(
            "EntryDependencyController",
            "KnowledgeSubmissionController", "MetricSettlementController",
            "PlatformComponentPackageController", "ProductSourceFunctionController",
            "WorkbenchPanelReadsController");
    private static final Map<String, Set<String>> SERVICE_METHODS = Map.of(
            "AdminController", Set.of("publishPlatformSemantics"),
            "AgentExecutionController", Set.of("validate", "prepare", "resolve"),
            "ApplicationController", Set.of("panelUsesByPanel", "declare"),
            "AuthorizationPolicyGovernanceController", Set.of("entryRoots", "grantEntries",
                    "inspectAccess", "graphFacts"),
            "AgentChannelController", Set.of("sessionActor", "restore", "list", "prepare", "settle", "cancel", "read"),
            "KnowledgeGovernanceController", Set.of("register", "closePlatform"),
            "OntologyGenerationController", Set.of("authoring", "closeAuthoring"),
            "OntologyRetrievalController", Set.of("adoptQuality", "caller", "userQuotes", "closeScope"));

    private final WebApplicationContextRunner application = new WebApplicationContextRunner()
            .withUserConfiguration(RAGMain.class)
            .withPropertyValues(
                    "spring.autoconfigure.exclude=org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration",
                    "SA_TOKEN_JWT_SECRET=assembly-test-jwt-secret",
                    "ONTOMATO_AUTH_SALT=assembly-test-auth-salt",
                    "ONTOMATO_QUERY_SERVICE_TOKEN=" + SERVICE_TOKEN)
            .withInitializer(context -> context.addBeanFactoryPostProcessor(factory -> {
                // Use the production definitions while keeping database and scheduled work dormant.
                for (String name : factory.getBeanDefinitionNames()) {
                    factory.getBeanDefinition(name).setLazyInit(true);
                }
                factory.registerSingleton("userPermissionSvcImpl", mock(UserPermissionSvcImpl.class));
                factory.registerSingleton("userSvcImpl", mock(UserSvcImpl.class));
            }));

    @Test
    void theProductRegistersOneUnqualifiedBeanForEachAssemblyType() {
        application.run(context -> {
            assertNull(context.getStartupFailure());
            assertEquals(0, context.getEnvironment().getActiveProfiles().length);
            var factory = context.getSourceApplicationContext().getBeanFactory();
            assertAll(List.of(
                    AgentExecutionIdentity.class, ApplicationAccess.class, AuthExceptionAdvice.class,
                    AuthExceptionHandler.class, AuthorizationPolicies.class, AuthorizationSubjects.class,
                    BaseConfiguration.class, DomainSvcImpl.class, JdbcAuthorizationStore.class,
                    JdbcConfig.class, ManagementEndpointConfig.class, ManagementOperations.class,
                    MemberAssignmentAuthority.class, MemberCapabilityGrantLookup.class, MemberCapabilityGrantQuery.class,
                    MemberIdentitySnapshotLookup.class, MemberOrganizationDirectory.class, MemberPermissionPolicyDirectory.class,
                    MemberPlatformAccessQuery.class, MemberPrincipalDirectory.class, MemberSubjectAttributeLookup.class,
                    MemberSubjectDirectory.class, MemberWorkflowGrantSink.class, PresetAgentPolicies.class,
                    PresetAgentRolePolicies.class, QueryGrantFilter.class, SSOProps.class,
                    SaServletFilter.class, SaTokenIdentityService.class, ScheduleIdentity.class,
                    SchemaPermissionServiceImpl.class, StpInterface.class, StpLogic.class,
                    SuperAdminSeedImpl.class, UserPermissionSvc.class, UserPermissionSvcImpl.class,
                    WorkbenchServiceAuthentication.class
            ).stream().map(type -> () -> {
                String[] names = context.getBeanNamesForType(type, true, false);
                assertEquals(1, names.length, () -> type.getName() + ": " + List.of(names));
                String name = names[0];
                var definition = (AbstractBeanDefinition) factory.getMergedBeanDefinition(name);
                assertFalse(definition.isPrimary(), name);
                assertNull(factory.findAnnotationOnBean(name, Primary.class, false), name);
                assertNull(factory.findAnnotationOnBean(name, Conditional.class, false), name);
            }));
        });
    }

    @Test
    void theProductRegistersOnlyBusinessKnowledgeApprovalRefusalsRead() {
        application.run(context -> {
            assertNull(context.getStartupFailure());
            var registry = Set.of(context.getBeanNamesForType(WorkbenchPanelRead.class, true, false));
            assertTrue(registry.contains("businessKnowledgePanelApprovalRefusals"));
            assertFalse(registry.contains("businessKnowledgePanelApprovalStatuses"));
        });
    }

    @Test
    void registeredEndpointsKeepTheirAccessRequirements() throws Exception {
        URL[] roots = {DEFAULTS.toUri().toURL()};
        try (var loader = new URLClassLoader(roots, getClass().getClassLoader())) {
            application.withClassLoader(loader).run(context -> {
                assertNull(context.getStartupFailure());
                var methods = context.getBean("requestMappingHandlerMapping", RequestMappingHandlerMapping.class);
                var routes = new TreeSet<String>();
                var oldContext = SaManager.getSaTokenContext();
                var oldConfig = SaManager.getConfig();
                var oldDao = SaManager.getSaTokenDao();
                var oldLogic = StpUtil.getStpLogic();
                var oldMatcher = SaStrategy.instance.routeMatcher;
                var oldCrypto = AuthCrypto.isInitialized() ? AuthCrypto.current() : null;
                try {
                    context.getBean(SpringBeanUtil.class);
                    context.getBean(AuthCrypto.class);
                    SaManager.setConfig(new SaTokenConfig().setIsPrint(false).setDataRefreshPeriod(-1));
                    SaManager.setSaTokenDao(new SaTokenDaoDefaultImpl());
                    SaManager.setSaTokenContext(new SaTokenContextForSpringInJakartaServlet());
                    StpUtil.setStpLogic(new StpLogic("login"));
                    var filter = context.getBean(SaServletFilter.class);
                    var publicQueryPaths = OntologyQueryOpenApi.dataEnginePaths();
                    for (var entry : methods.getHandlerMethods().entrySet()) {
                        var mapping = entry.getKey();
                        var handler = entry.getValue();
                        if (!handler.getBeanType().getName().startsWith(RAGMain.class.getPackageName() + ".")) continue;
                        var verbs = mapping.getMethodsCondition().getMethods();
                        for (String path : mapping.getPatternValues()) {
                            for (RequestMethod verb : verbs.isEmpty() ? Set.of(RequestMethod.GET) : verbs) {
                                String probePath = path.replaceAll("\\{(?:[^{}]|\\{[^{}]*})*}", "ci-sample");
                                String sso = ssoGate(filter, verb.name(), probePath);
                                // A file suffix in a path variable must not change whether the sign-in check applies.
                                if (!probePath.equals(path)) assertEquals(sso,
                                        ssoGate(filter, verb.name(), probePath.replace("ci-sample", "ci-sample.json")), path);
                                if (publicQueryPaths.contains(probePath)) {
                                    assertJsonUnauthorized(filter, new MockHttpServletRequest(verb.name(), probePath));
                                    var invalidKey = new MockHttpServletRequest(verb.name(), probePath);
                                    invalidKey.addHeader("X-API-Key", "invalid-assembly-test-key");
                                    assertJsonUnauthorized(filter, invalidKey);
                                    var shareOnly = new MockHttpServletRequest(verb.name(), probePath);
                                    shareOnly.addHeader("X-Ontomato-Share", "assembly-test-share");
                                    assertJsonUnauthorized(filter, shareOnly);
                                }
                                var conditions = new StringBuilder();
                                for (var condition : List.of(mapping.getParamsCondition(), mapping.getHeadersCondition(),
                                        mapping.getConsumesCondition(), mapping.getProducesCondition())) {
                                    if (!condition.isEmpty()) conditions.append(' ').append(condition);
                                }
                                String method = verbs.isEmpty() ? "ANY" : verb.name();
                                assertTrue(routes.add(method + " " + path + conditions + "\t" + sso + "\t"
                                        + handlerGate(handler)), mapping.toString());
                            }
                        }
                    }
                    var privateRoute = new MockHttpServletRequest("POST", "/ontology/query/metrics/describe");
                    assertEquals(302, unauthenticatedResponse(filter, privateRoute).getStatus());
                    var ordinaryLogin = new MockHttpServletRequest("GET", "/platform/applications/resolve-entry");
                    ordinaryLogin.addHeader("X-Ontomato-Share", "assembly-test-share");
                    ordinaryLogin.addHeader("X-Requested-With", "XMLHttpRequest");
                    assertJsonUnauthorized(filter, ordinaryLogin);
                    for (String suffix : List.of(".json", ".js", ".html", ".txt", ".xml", ".png")) {
                        var suffixed = new MockHttpServletRequest("POST", "/ontology/query/metrics/describe" + suffix);
                        assertEquals(302, unauthenticatedResponse(filter, suffixed).getStatus(), suffix);
                    }

                    var staticMapping = context.getBean("resourceHandlerMapping", HandlerMapping.class);
                    for (String path : publicFiles()) {
                        var request = new MockHttpServletRequest("GET", path);
                        request.setServletPath(path);
                        ServletRequestPathUtils.parseAndCache(request);
                        var chain = staticMapping.getHandler(request);
                        assertNotNull(chain, path);
                        var handler = assertInstanceOf(ResourceHttpRequestHandler.class, chain.getHandler());
                        var response = new MockHttpServletResponse();
                        for (var interceptor : chain.getInterceptorList()) {
                            assertTrue(interceptor.preHandle(request, response, handler), path);
                        }
                        handler.handleRequest(request, response);
                        assertEquals(200, response.getStatus(), path);
                        routes.add("GET " + path + "\t" + ssoGate(filter, "GET", path) + "\tstatic");
                    }
                } finally {
                    RequestContextHolder.resetRequestAttributes();
                    StpUtil.setStpLogic(oldLogic);
                    SaManager.setConfig(oldConfig);
                    SaManager.setSaTokenDao(oldDao);
                    SaManager.setSaTokenContext(oldContext);
                    SaStrategy.instance.routeMatcher = oldMatcher;
                    if (oldCrypto == null) AuthCrypto.clearActive();
                    else AuthCrypto.install(oldCrypto);
                }
                assertFalse(routes.isEmpty());
                String actual = "Mapping\tSSO gate\tHandler gate\n" + String.join("\n", routes) + "\n";
                try (var expected = getClass().getResourceAsStream("/" + SNAPSHOT)) {
                    if (expected != null && actual.equals(new String(expected.readAllBytes(), StandardCharsets.UTF_8)
                            .replace("\r\n", "\n"))) {
                        return;
                    }
                    Path generated = Path.of("target", SNAPSHOT);
                    Files.writeString(generated, actual);
                    fail("Endpoint access changed. Compare the baseline to " + generated);
                }
            });
        }
    }

    private static void assertJsonUnauthorized(SaServletFilter filter, MockHttpServletRequest request)
            throws IOException, jakarta.servlet.ServletException {
        var response = unauthenticatedResponse(filter, request);
        assertEquals(401, response.getStatus(), request.getRequestURI());
        assertTrue(new ObjectMapper().readTree(response.getContentAsByteArray()).isObject(), request.getRequestURI());
    }

    private static MockHttpServletResponse unauthenticatedResponse(SaServletFilter filter, MockHttpServletRequest request)
            throws IOException, jakarta.servlet.ServletException {
        request.setServletPath(request.getRequestURI());
        var response = new MockHttpServletResponse();
        RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(request, response));
        var chain = new MockFilterChain();
        filter.doFilter(request, response, chain);
        assertNull(chain.getRequest(), request.getRequestURI());
        return response;
    }

    private static String ssoGate(SaServletFilter filter, String verb, String path) throws IOException, jakarta.servlet.ServletException {
        var request = new MockHttpServletRequest(verb, path);
        request.setServletPath(path);
        request.addHeader("X-Requested-With", "XMLHttpRequest");
        var response = new MockHttpServletResponse();
        var chain = new MockFilterChain();
        RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(request, response));
        filter.doFilter(request, response, chain);
        if (chain.getRequest() != null) {
            return "public";
        }
        assertEquals(401, response.getStatus(), path);
        request.addHeader(WorkbenchServiceAuthentication.HEADER, SERVICE_TOKEN);
        filter.doFilter(request, new MockHttpServletResponse(), chain);
        assertNotNull(chain.getRequest(), () -> "SSO blocked the service token for " + verb + " " + path);
        return "login-or-service-token";
    }

    private static String handlerGate(HandlerMethod handler) {
        String controller = handler.getBeanType().getSimpleName();
        String method = handler.getMethod().getName();
        var operation = handler.getMethodAnnotation(ManagementEndpoint.class);
        if (operation != null && operation.enforced()) {
            return (operation.systemAdministrator() ? "super-admin-or-domain-operation:" : "domain-operation:")
                    + String.join(",", operation.value());
        }
        assertTrue(handler.hasMethodAnnotation(Owned.class) || handler.getBeanType().isAnnotationPresent(Owned.class),
                () -> "No access rule for " + handler);
        if (SUPER_ADMIN_CONTROLLERS.contains(controller) || ("UserController".equals(controller)
                && Set.of("setGlobalUserEnabled", "searchGlobalAccounts", "deleteGlobalByIds", "unlockGlobalAccount",
                        "revokeGlobalAccountSessions", "configureGlobalAccountLifecycle", "queryGlobalSecurityAudit",
                        "securityAuditDailyReport").contains(method))) {
            return "super-admin";
        }
        if ("SSOController".equals(controller)) {
            return switch (method) {
                case "verifyToken", "issueInternalApiKey" -> "login";
                case "verifyByApiKey" -> "api-key";
                case "verifyTicket" -> "login-ticket";
                default -> "handler-owned";
            };
        }
        if ("PraxisStepCredentialController".equals(controller)) {
            return "register".equals(method) ? "praxis-service-token-and-user" : "praxis-service-token";
        }
        if ("PraxisWorkflowController".equals(controller)) {
            return "praxis-service-token";
        }
        if ("InternalDomainController".equals(controller)) {
            return "service-token-or-praxis-service-token";
        }
        if ("GovernedProductStorageController".equals(controller)) {
            return switch (method) {
                case "upsert", "batchUpsert", "delete" -> "service-token-and-conditional-user";
                case "productGraph" -> "service-token-and-user";
                default -> "service-token";
            };
        }
        if ("WorkbenchPanelReadsController".equals(controller)
                || ("ObjectAuthorizationController".equals(controller) && "decideBatch".equals(method))
                || ("DomainComponentPackageController".equals(controller) && Set.of("resolve", "asset").contains(method))) {
            return "service-token-and-user-or-share";
        }
        if ("ObjectAuthorizationController".equals(controller) || "WorkbenchManagementController".equals(controller)
                || "DomainComponentPackageController".equals(controller)
                || ("ApplicationController".equals(controller)
                    && Set.of("registeredEntry", "relocateSource", "prepareSourcePublication", "publishValidatedSource", "candidateEntryResolution",
                        "preparePanelOperation", "commitPanelOperation").contains(method))
                || ("AuthorizationPolicyGovernanceController".equals(controller)
                    && SERVICE_METHODS.get(controller).contains(method))) {
            return "service-token-and-user";
        }
        if ("ApplicationShareLinksController".equals(controller)) {
            return switch (method) {
                case "access" -> "service-token-and-share";
                case "revokeFromPanel" -> "service-token-and-user";
                default -> "login";
            };
        }
        if (SERVICE_CONTROLLERS.contains(controller) || SERVICE_METHODS.getOrDefault(controller, Set.of()).contains(method)) {
            return "service-token";
        }
        if ("OntologyQueryController".equals(controller) && "vectorAttachment".equals(method)) {
            return "python-execution-grant:read/write/trial+DETAIL+row+current-scope-attachment";
        }
        if ("MarketInstallationController".equals(controller) && "upgradeInventory".equals(method)) {
            return "service-token-and-user:super-admin-all-or-domain-market.read+no-preview+no-agent+credential-scope-only";
        }
        if ("MarketInstallationController".equals(controller) && "executionEngineUsage".equals(method)) {
            return "service-token-and-user:super-admin-only+no-preview+no-agent";
        }
        if ("OntologyRetrievalController".equals(controller) && "runtimeContext".equals(method)) {
            return "query-grant";
        }
        if ("AppEntryController".equals(controller)) {
            return "application-entry-credential";
        }
        if ("ApplicationEntryController".equals(controller) && "cookie".equals(method)) {
            return "login";
        }
        return "handler-owned";
    }

    private static Set<String> publicFiles() throws IOException {
        var paths = new TreeSet<String>();
        Path directory = DEFAULTS.resolve("public");
        if (!Files.isDirectory(directory)) return paths;
        try (var files = Files.walk(directory)) {
            files.filter(Files::isRegularFile).map(directory::relativize)
                    .forEach(file -> paths.add("/" + file.toString().replace('\\', '/')));
        }
        return paths;
    }
}
