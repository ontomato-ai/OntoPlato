package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.lang.reflect.Proxy;

import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.boot.CommandLineRunner;
import org.springframework.test.util.ReflectionTestUtils;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

import cn.dev33.satoken.exception.BackResultException;
import cn.dev33.satoken.fun.strategy.SaRouteMatchFunction;
import cn.dev33.satoken.strategy.SaStrategy;
import io.ontomato.dataengine.config.BaseConfiguration;
import io.ontomato.dataengine.controller.InternalDomainController;
import io.ontomato.dataengine.controller.PraxisStepCredentialController;
import io.ontomato.dataengine.service.PraxisServiceAuthentication;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import jakarta.servlet.http.HttpServletResponse;

/** A public service endpoint declares itself only by checking the service token; the login filter keeps no path list. */
class ServiceTokenLoginTest {
    private static final String PATH = "/platform/a-service-endpoint-added-later";
    private SaRouteMatchFunction previousRouteMatcher;

    @BeforeEach
    void registerRouteMatcher() throws Exception {
        previousRouteMatcher = SaStrategy.instance.routeMatcher;
        CommandLineRunner register = ReflectionTestUtils.invokeMethod(new BaseConfiguration(), "saCustomRegister");
        register.run();
    }

    @AfterEach
    void restoreRouteMatcher() {
        SaStrategy.instance.routeMatcher = previousRouteMatcher;
    }

    @Test
    void aValidServiceTokenPassesOnAnyPathAndAnythingElseWithoutLoginIsRefused() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        var filter = f.loginFilter("service-token");

        f.request(null, PATH);
        f.headers.put(WorkbenchServiceAuthentication.HEADER, "service-token");
        filter.auth.run(null);

        for (String supplied : new String[] {null, "another-token"}) {
            f.request(null, PATH);
            if (supplied != null) f.headers.put(WorkbenchServiceAuthentication.HEADER, supplied);
            int[] status = {0};
            HttpServletResponse response = (HttpServletResponse) Proxy.newProxyInstance(getClass().getClassLoader(),
                    new Class<?>[] {HttpServletResponse.class}, (proxy, method, args) -> {
                        if (method.getName().equals("setStatus")) status[0] = (int) args[0];
                        return null;
                    });
            RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(f.servlet, response));
            assertThrows(BackResultException.class, () -> filter.auth.run(null));
            assertEquals(401, status[0]);
        }
    }

    @Test
    void praxisServiceTokenPassesOnlyForAllowedInternalPaths() throws Exception {
        var f = new DomainIdentityContractTest.Fixture();
        var filter = f.loginFilter("workbench-token", "praxis-token");

        for (String allowedPath : new String[] {
                PraxisStepCredentialController.PATH,
                InternalDomainController.IDS_PATH
        }) {
            f.request(null, allowedPath);
            f.headers.put(PraxisServiceAuthentication.HEADER, "praxis-token");
            filter.auth.run(null);
        }

        for (String invalidToken : new String[] {null, "wrong-praxis-token"}) {
            f.request(null, InternalDomainController.IDS_PATH);
            if (invalidToken != null) f.headers.put(PraxisServiceAuthentication.HEADER, invalidToken);
            int[] status = {0};
            HttpServletResponse response = (HttpServletResponse) Proxy.newProxyInstance(getClass().getClassLoader(),
                    new Class<?>[] {HttpServletResponse.class}, (proxy, method, args) -> {
                        if (method.getName().equals("setStatus")) status[0] = (int) args[0];
                        return null;
                    });
            RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(f.servlet, response));
            assertThrows(BackResultException.class, () -> filter.auth.run(null));
            assertEquals(401, status[0]);
        }

        for (String disallowedPath : new String[] {
                PATH,
                "/internal/agent-execution/resolve",
                "/internal/domains/other",
                "/workflow/save"
        }) {
            f.request(null, disallowedPath);
            f.headers.put(PraxisServiceAuthentication.HEADER, "praxis-token");
            int[] status = {0};
            HttpServletResponse response = (HttpServletResponse) Proxy.newProxyInstance(getClass().getClassLoader(),
                    new Class<?>[] {HttpServletResponse.class}, (proxy, method, args) -> {
                        if (method.getName().equals("setStatus")) status[0] = (int) args[0];
                        return null;
                    });
            RequestContextHolder.setRequestAttributes(new ServletRequestAttributes(f.servlet, response));
            assertThrows(BackResultException.class, () -> filter.auth.run(null), disallowedPath);
            assertEquals(401, status[0], disallowedPath);
        }
    }
}
