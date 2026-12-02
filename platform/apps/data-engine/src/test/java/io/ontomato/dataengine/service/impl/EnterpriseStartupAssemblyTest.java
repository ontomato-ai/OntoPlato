package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.mock;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.boot.CommandLineRunner;
import org.springframework.boot.test.context.runner.WebApplicationContextRunner;
import org.springframework.mock.web.MockFilterChain;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.mock.web.MockHttpServletResponse;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMethod;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.handler.MappedInterceptor;
import org.springframework.web.servlet.mvc.method.RequestMappingInfo;
import org.springframework.web.servlet.mvc.method.annotation.RequestMappingHandlerMapping;
import org.springframework.web.util.ServletRequestPathUtils;
import org.springframework.context.ApplicationContext;
import io.ontomato.dataengine.RAGMain;
import io.ontomato.dataengine.config.BaseConfiguration;
import io.ontomato.dataengine.service.IdentityService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.sys.UserPermissionSvc;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.impl.SaTokenIdentityService;
import io.ontomato.dataengine.util.SpringBeanUtil;
import cn.dev33.satoken.SaManager;
import cn.dev33.satoken.config.SaTokenConfig;
import cn.dev33.satoken.dao.SaTokenDaoDefaultImpl;
import cn.dev33.satoken.filter.SaServletFilter;
import cn.dev33.satoken.spring.SaTokenContextForSpringInJakartaServlet;
import cn.dev33.satoken.strategy.SaStrategy;
import cn.dev33.satoken.stp.StpLogic;
import cn.dev33.satoken.stp.StpUtil;

class EnterpriseStartupAssemblyTest {
    private final WebApplicationContextRunner application = new WebApplicationContextRunner()
            .withUserConfiguration(RAGMain.class)
            .withPropertyValues(
                    "spring.autoconfigure.exclude=org.springframework.boot.autoconfigure.jdbc.DataSourceAutoConfiguration",
                    "SA_TOKEN_JWT_SECRET=assembly-test-jwt-secret",
                    "ONTOMATO_AUTH_SALT=assembly-test-auth-salt")
            .withInitializer(context -> context.addBeanFactoryPostProcessor(factory -> {
                // Discover production mappings without initializing databases, jobs or endpoint dependencies.
                for (String name : factory.getBeanDefinitionNames()) factory.getBeanDefinition(name).setLazyInit(true);
                factory.registerSingleton("userPermissionSvcImpl", mock(UserPermissionSvc.class));
                factory.registerSingleton("userSvcImpl", mock(UserSvc.class));
            }));

    @Test
    void fullApplicationStartsWithoutLazyBeansOrCircularReferences(
            @org.junit.jupiter.api.io.TempDir java.nio.file.Path directory) throws Exception {
        org.junit.jupiter.api.Assumptions.assumeTrue(
                System.getenv("STARTUP_TEST_DATABASE_URL") != null,
                "Set STARTUP_TEST_DATABASE_URL to a disposable local pgvector PostgreSQL server");
        String classpath =
                java.util.Arrays.stream(
                                System.getProperty("java.class.path")
                                        .split(java.util.regex.Pattern.quote(java.io.File.pathSeparator)))
                        .filter(entry -> !entry.replace('\\', '/').endsWith("/test-classes"))
                        .map(entry -> java.nio.file.Path.of(entry).toAbsolutePath().toString())
                        .collect(java.util.stream.Collectors.joining(java.io.File.pathSeparator));
        classpath +=
                java.io.File.pathSeparator
                        + java.nio.file.Path.of("../../packages/data-engine-enterprise/conf-defaults")
                                .toRealPath();
        classpath +=
                java.io.File.pathSeparator
                        + java.nio.file.Path.of("../../../ontomato/packages/data-engine-core/conf-defaults")
                                .toRealPath();
        java.nio.file.Path log = directory.resolve("startup.log");
        ProcessBuilder builder =
                new ProcessBuilder(
                                java.nio.file.Path.of(System.getProperty("java.home"), "bin", "java").toString(),
                                "-cp",
                                classpath,
                                java.nio.file.Path.of(
                                                "../../../ontomato/scripts/data-engine/StartupContextProbe.java")
                                        .toRealPath()
                                        .toString(),
                                "io.ontomato.dataengine.service.sys.impl.SaTokenIdentityService",
                                "io.ontomato.dataengine.service.sys.impl.UserPermissionSvcImpl")
                        .directory(directory.toFile())
                        .redirectErrorStream(true)
                        .redirectOutput(log.toFile());
        builder.environment()
                .put("ONTOMATO_SKILLS_DIR", java.nio.file.Path.of("../../../skills").toRealPath().toString());
        Process child = builder.start();
        try {
            assertTrue(
                    child.waitFor(90, java.util.concurrent.TimeUnit.SECONDS),
                    "Application startup timed out");
            String output = java.nio.file.Files.readString(log);
            assertEquals(0, child.exitValue(), output);
            System.out.println(output);
        } finally {
            if (child.isAlive()) {
                child.destroyForcibly();
                child.waitFor();
            }
        }
    }


    @Test
    void theApplicationSelectsEnterpriseIdentityAndRefusesAnUnauthenticatedRequestWithoutAProfile() {
        application.run(context -> {
            assertNull(context.getStartupFailure());
            assertEquals(0, context.getEnvironment().getActiveProfiles().length);
            IdentityService identity = context.getBean(IdentityService.class);
            assertInstanceOf(SaTokenIdentityService.class, identity);
            context.getBean(SpringBeanUtil.class);
            SaManager.setConfig(new SaTokenConfig().setIsPrint(false).setDataRefreshPeriod(-1));
            SaManager.setSaTokenDao(new SaTokenDaoDefaultImpl());
            SaManager.setSaTokenContext(new SaTokenContextForSpringInJakartaServlet());
            StpUtil.setStpLogic(new StpLogic("login"));
            context.getBean("saCustomRegister", CommandLineRunner.class).run();
            var mvc = MockMvcBuilders.standaloneSetup(new IdentityProbe(identity))
                    .addFilters(context.getBean(SaServletFilter.class)).build();
            mvc.perform(get("/identity-probe").header("X-Requested-With", "XMLHttpRequest"))
                    .andExpect(status().isUnauthorized()).andExpect(jsonPath("$.code").value(401));
        });
    }

    @Test
    void registeredHandlersHaveAccessRules() {
        application.run(context -> {
            var handlers = registeredHandlers(context);
            var registry = new AccessInterceptors();
            context.getBean(BaseConfiguration.class).addInterceptors(registry);
            var operations = context.getBean(ManagementOperations.class);
            assertAll(handlers.stream().map(entry -> () -> {
                var mapping = entry.getKey();
                var handler = entry.getValue();
                var operation = handler.getMethodAnnotation(ManagementEndpoint.class);
                String endpoint = mapping + " -> " + handler;
                for (String path : mapping.getPatternValues()) {
                    var request = new MockHttpServletRequest("GET", samplePath(path));
                    ServletRequestPathUtils.parseAndCache(request);
                    var response = new MockHttpServletResponse();
                    assertDoesNotThrow(() -> {
                        for (var interceptor : registry.registered()) {
                            if (interceptor.matches(request)) {
                                assertTrue(interceptor.preHandle(request, response, handler));
                            }
                        }
                        if (operation != null) operations.require(operation.value());
                    }, endpoint);
                }
            }));
        });
    }

    @Test
    void aValidWorkbenchServiceTokenPassesSsoOnEveryRegisteredRoute() {
        String serviceToken = "ci-workbench-service-token";
        application.withPropertyValues("ONTOMATO_QUERY_SERVICE_TOKEN=" + serviceToken).run(context -> {
            var handlers = registeredHandlers(context);
            var filter = context.getBean(SaServletFilter.class);
            context.getBean(SpringBeanUtil.class);
            var previousContext = SaManager.getSaTokenContext();
            var previousRouteMatcher = SaStrategy.instance.routeMatcher;
            try {
                SaManager.setSaTokenContext(new SaTokenContextForSpringInJakartaServlet());
                context.getBean("saCustomRegister", CommandLineRunner.class).run();
                assertAll(handlers.stream().map(entry -> () -> {
                    var mapping = entry.getKey();
                    var methods = mapping.getMethodsCondition().getMethods();
                    for (String path : mapping.getPatternValues()) {
                        for (RequestMethod method : methods.isEmpty() ? Set.of(RequestMethod.GET) : methods) {
                            var request = new MockHttpServletRequest(method.name(), samplePath(path));
                            request.setServletPath(request.getRequestURI());
                            request.addHeader(WorkbenchServiceAuthentication.HEADER, serviceToken);
                            var response = new MockHttpServletResponse();
                            var chain = new MockFilterChain();
                            RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(request, response));
                            filter.doFilter(request, response, chain);
                            assertNotNull(chain.getRequest(), () -> "Enterprise SSO blocked " + method + " " + path
                                    + " -> " + entry.getValue() + " (HTTP " + response.getStatus() + ")");
                        }
                    }
                }));
            } finally {
                RequestContextHolder.resetRequestAttributes();
                SaManager.setSaTokenContext(previousContext);
                SaStrategy.instance.routeMatcher = previousRouteMatcher;
            }
        });
    }

    private static List<Map.Entry<RequestMappingInfo, HandlerMethod>> registeredHandlers(ApplicationContext context) {
        String applicationPackage = RAGMain.class.getPackageName() + ".";
        var handlers = context.getBean("requestMappingHandlerMapping", RequestMappingHandlerMapping.class)
                .getHandlerMethods().entrySet().stream()
                .filter(entry -> entry.getValue().getBeanType().getName().startsWith(applicationPackage))
                .toList();
        assertFalse(handlers.isEmpty(), "No data engine request mappings discovered");
        return handlers;
    }

    private static String samplePath(String mapping) {
        // The login filter sees a concrete servlet path, not Spring's path variable templates.
        return mapping.replaceAll("\\{[^/}]+}", "ci-sample");
    }

    private static final class AccessInterceptors extends InterceptorRegistry {
        List<MappedInterceptor> registered() {
            return getInterceptors().stream().map(MappedInterceptor.class::cast).toList();
        }
    }

    @RestController
    class IdentityProbe {
        private final IdentityService identity;
        IdentityProbe(IdentityService identity) { this.identity = identity; }
        @GetMapping("/identity-probe")
        String current() { return String.valueOf(identity.getCurrentUserId()); }
    }
}
