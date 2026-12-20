package io.ontomato.dataengine.config;

import java.io.IOException;
import java.util.Arrays;
import java.util.HashSet;
import java.util.Objects;
import java.util.Set;

import org.springframework.beans.factory.annotation.Autowired;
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

import io.ontomato.dataengine.core.utils.CommUtils;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.dao.sys.SysSaTokenKVDao;
import io.ontomato.dataengine.controller.OntologyQueryController;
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
import cn.dev33.satoken.session.SaSession;
import cn.dev33.satoken.session.SaSessionCustomUtil;
import cn.dev33.satoken.spring.SaTokenContextRegister;
import cn.dev33.satoken.spring.SpringMVCUtil;
import cn.dev33.satoken.spring.pathmatch.SaPathMatcherHolder;
import cn.dev33.satoken.stp.StpLogic;
import cn.dev33.satoken.stp.StpUtil;
import cn.dev33.satoken.strategy.SaStrategy;
import cn.dev33.satoken.util.SaFoxUtil;
import cn.dev33.satoken.util.SaResult;

import io.ontomato.dataengine.service.identityplugin.IdentityPluginRegistry;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpSession;

@Configuration
// @EnableAsync
@PropertySource({"classpath:datarag-enterprise.properties"})
@EnableConfigurationProperties({SSOProps.class, DataGovernanceProps.class})
public class BaseConfiguration implements WebMvcConfigurer {

    Set<String> permitAll = new HashSet<>(Arrays.asList("/rsm/**", "/favicon.*", "/**/*.js", "/**/*.css", "/**/*.jpg", "/**/*.jpeg", "/**/*.bmp", //
            "/**/*.gif", "/**/*.png", "/**/*.ico", "/**/*.swf", "/**/*.eot", //
            "/**/*.svg", "/**/*.ttf", "/**/*.woff", "/**/*.woff2", "/**/*.htm", //
            "/**/*.html", "/**/*.txt", //
            "/**/*.xml",
            // spring default error address
            "/error"));

    SSOProps ssoProps;

    @Autowired
    public void setSSOProps(SSOProps ssoProps) {
        this.ssoProps = ssoProps;
        permitAll.addAll(ssoProps.getPermitAll());
    }

    @Bean
    @DependsOn("jdbcInitDb")
    SaTokenDaoImpl saTokenDao(SysSaTokenKVDao kvDao) {
        return new SaTokenDaoImpl(kvDao);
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

                    // Cross-domain login handling
                    String requestPath = SaHolder.getRequest().getRequestPath();
                    String url = SaHolder.getRequest().getUrl();
                    String loginPagePath = ssoProps.getLoginPageUrl();
                    if (Objects.equals(requestPath, loginPagePath) || Objects.equals(url, ssoProps.getLoginPageUrl())) {
                        String ticket = SaHolder.getRequest().getParam("ticket");
                        if (ticket != null) {
                            SaSession saSession = SaSessionCustomUtil.getSessionById(ticket);
                            if (saSession != null) {
                                String back = (String) saSession.get("SSO_BACK_URL");
                                String clientId = (String) saSession.get("SSO_CLIENT_ID");

                                HttpServletRequest source = (HttpServletRequest) SaHolder.getRequest().getSource();
                                HttpSession session = source.getSession();

                                if (!CommUtils.isEmpty(back)) {
                                    session.setAttribute("SSO_BACK_URL", back);
                                }
                                if (!CommUtils.isEmpty(clientId)) {
                                    session.setAttribute("SSO_CLIENT_ID", clientId);
                                }
                                SaSessionCustomUtil.deleteSessionById(ticket);
                            }
                        }
                    }
                }).setAuth(obj -> {
                    String requestPath = SaHolder.getRequest().getRequestPath();
                    if (!OntologyQueryController.OPENAPI_PATH.equals(requestPath)
                            && SaRouter.isMatch("/**/*.json", requestPath)) return;

                    // Platform service calls are authenticated by the platform; each endpoint decides what the service may do.
                    HttpServletRequest servletRequest = SpringMVCUtil.getRequest();
                    // Synchronization service calls authenticate with their dedicated write token; the four explicit
                    // write endpoints then take sandbox/domain context from the payload (see WriteFunctionOperationController).
                    String syncWriteToken = System.getenv("DATA_ENGINE_SYNC_WRITE_TOKEN");
                    String suppliedSyncWriteToken = servletRequest.getHeader("X-Data-Sync-Write-Token");
                    if (syncWriteToken != null && !syncWriteToken.isBlank() && suppliedSyncWriteToken != null
                            && java.security.MessageDigest.isEqual(syncWriteToken.getBytes(java.nio.charset.StandardCharsets.UTF_8),
                                    suppliedSyncWriteToken.getBytes(java.nio.charset.StandardCharsets.UTF_8))) return;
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
                            String back = SaFoxUtil.joinParam(SaHolder.getRequest().getUrl(), SpringMVCUtil.getRequest().getQueryString());
                            SaHolder.getResponse().redirect("/sso/login?back=" + SaFoxUtil.encodeUrl(back));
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
