package io.ontomato.dataengine.config;

import java.io.IOException;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Set;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.context.properties.EnableConfigurationProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.context.annotation.DependsOn;
import org.springframework.context.annotation.PropertySource;
import org.springframework.http.HttpStatus;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.dao.sys.SysSaTokenKVDao;
import io.ontomato.dataengine.controller.sys.SiteAppearanceController;
import io.ontomato.dataengine.openapi.OntologyQueryOpenApi;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.PraxisServiceAuthentication;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.impl.SaTokenDaoImpl;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;

import cn.dev33.satoken.context.SaHolder;
import cn.dev33.satoken.filter.SaServletFilter;
import cn.dev33.satoken.interceptor.SaInterceptor;
import cn.dev33.satoken.jwt.StpLogicJwtForSimple;
import cn.dev33.satoken.router.SaRouter;
import cn.dev33.satoken.spring.SaTokenContextRegister;
import cn.dev33.satoken.spring.SpringMVCUtil;
import cn.dev33.satoken.spring.pathmatch.SaPathMatcherHolder;
import cn.dev33.satoken.stp.StpLogic;
import cn.dev33.satoken.stp.StpUtil;
import cn.dev33.satoken.strategy.SaStrategy;
import cn.dev33.satoken.util.SaResult;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import jakarta.servlet.http.HttpServletRequest;

@Configuration
// @EnableAsync
@PropertySource({"classpath:datarag-enterprise.properties"})
@EnableConfigurationProperties(SSOProps.class)
public class BaseConfiguration implements WebMvcConfigurer {

    // The data engine serves no static files: an address skips the sign-in check only when it is listed here by name,
    // never by its suffix. Spring's error address is the only fixed one.
    Set<String> permitAll = new HashSet<>(Arrays.asList("/error"));

    SSOProps ssoProps;

    @Autowired
    public void setSSOProps(SSOProps ssoProps) {
        this.ssoProps = ssoProps;
        permitAll.addAll(ssoProps.getPermitAll());
    }

    @Bean
    @DependsOn("jdbcInitDb")
    SaTokenDaoImpl saTokenDao(SysSaTokenKVDao kvDao, @Value("${SA_TOKEN_SHARED_STORE:false}") boolean sharedStore) {
        return new SaTokenDaoImpl(kvDao, sharedStore);
    }

    @Bean
    StpLogic getStpLogicJwt() {
        return new StpLogicJwtForSimple();
    }

    @Bean
    SaServletFilter getSaServletFilter(SSOProps ssoProps, UserSvc userSvc,
            WorkbenchServiceAuthentication workbench, PraxisServiceAuthentication praxisAuth,
            SaTokenContextRegister saTokenContextRegister) throws IOException {
        // Sa-Token's context register installs PathPatternParser as the global route matcher, which rejects the Ant
        // patterns below (such as "/**/*.js"). Taking the register as a parameter builds this filter after it, so the
        // Ant matcher Spring MVC also uses here is in place before the server accepts its first request.
        SaStrategy.instance.routeMatcher = SaPathMatcherHolder.getPathMatcher()::match;
        var publicQueryPaths = OntologyQueryOpenApi.dataEnginePaths();
        return new SaServletFilter()
                // validate all
                .addInclude("/**")
                //permit all
//                .addExclude("/**")
                // permit
                .addExclude(permitAll.toArray(new String[permitAll.size()]))
                .addExclude("/internal/app-entry", "/platform/applications/entry-cookie",
                        IdentityPluginRegistry.REDIRECT_PATH + "/*/login",
                        IdentityPluginRegistry.REDIRECT_PATH + "/*/callback",
                        SiteAppearanceController.PATH)
                //
                .setBeforeAuth(a ->
                {
                    if (ssoProps.isApiKeyAuthEnabled()) {
                        String apiKey = SaHolder.getRequest().getHeader(ssoProps.getApiKeyHeaderName());
                        if (apiKey != null && !apiKey.isBlank() && !StpUtil.isLogin()) {
                            UserDetail user = userSvc.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(apiKey));
                            if (user != null && user.isEnable()) {
                                HttpServletRequest request = (HttpServletRequest) SaHolder.getRequest().getSource();
                                ApiKeyRequest.bind(request, user, ssoProps.getApiKeySessionTimeout());
                            }
                        }
                    }

                }).setAuth(obj -> {
                    String requestPath = SaHolder.getRequest().getRequestPath();

                    // Platform service calls are authenticated by the platform; each endpoint decides what the service may do.
                    HttpServletRequest servletRequest = SpringMVCUtil.getRequest();
                    if (workbench.authenticated(servletRequest)) return;
                    if (PraxisServiceAuthentication.allowsPath(requestPath)
                            && praxisAuth.authenticated(servletRequest)) return;
                    if (servletRequest.getAttribute(io.ontomato.dataengine.service.QueryGrantService.ATTRIBUTE) != null) return;
                    // A trigger decides itself whether its HTTP ingress admits events without sign-in.
                    if (SaRouter.isMatch(io.ontomato.dataengine.schedules.PlatformTaskController.EVENTS_PATH, requestPath)) return;
                    if (io.ontomato.dataengine.util.SystemUtils.getCurUser() == null) {
                        // Return 401
                        if (publicQueryPaths.contains(requestPath) || SaHolder.getRequest().isAjax()) {
                            SpringMVCUtil.getResponse().setStatus(401);
                            String notLoggedIn = GovernancePanelCopy.of(servletRequest.getHeader(ControllerConst.LANG_HEADER_KEY))
                                    .get("auth.error.notLoggedIn");
                            SaRouter.back(SaResult.error(notLoggedIn).setCode(401).set("data", ssoProps.getAuthUrl()));
                        } else {
                            // Non-Ajax request, perform a redirect
                            SaHolder.getResponse().redirect(ssoProps.getLoginPageUrl());
                            SaRouter.back();
                        }
                    }
                });
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(new SaInterceptor(handler -> {
            if (!(handler instanceof HandlerMethod method)
                    || !method.getBeanType().getName().startsWith("io.ontomato.dataengine.")) return;
            var operation = method.getMethodAnnotation(ManagementEndpoint.class);
            if ((operation == null || !operation.enforced())
                    && !method.hasMethodAnnotation(Owned.class)
                    && !method.getBeanType().isAnnotationPresent(Owned.class)) {
                throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The handler has no registered access rule");
            }
        })).addPathPatterns("/**");
    }

}
