package io.ontomato.dataengine.config;

import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.SecurityAudit;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.method.HandlerMethod;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

@Configuration
public class ManagementEndpointConfig implements WebMvcConfigurer {
    private final ObjectProvider<ManagementRequestAccess> authorization;
    @org.springframework.beans.factory.annotation.Autowired(required = false)
    @org.springframework.context.annotation.Lazy
    private SecurityAudit audit;
    static final String AUDIT_FAILED = ManagementEndpointConfig.class.getName() + ".failed";
    private static final String AUDIT_EVENT = ManagementEndpointConfig.class.getName() + ".event";
    private record Change(String actorId, String domainId, String action) {}

    private static boolean monitored(String id) {
        return switch (id) {
            case "roles.save", "roles.delete", "roles.members.replace",
                 "members.save", "members.add", "members.remove", "members.import",
                 "members.permission-attributes.import", "members.permission-attributes.define",
                 "members.api-keys.revoke", "organization.units.save", "organization.units.delete",
                 "organization.memberships.replace", "organization.memberships.remove",
                 "organization.positions.save", "organization.positions.delete",
                 "organization.grants.save", "organization.grants.delete",
                 "authorization.policies.change" -> true;
            default -> false;
        };
    }

    public ManagementEndpointConfig(ObjectProvider<ManagementRequestAccess> authorization) {
        this.authorization = authorization;
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(new HandlerInterceptor() {
            @Override
            public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
                if (handler instanceof HandlerMethod method) {
                    var operation = method.getMethodAnnotation(ManagementEndpoint.class);
                    if (operation != null && audit != null && audit.enabled()) {
                        var action = java.util.Arrays.stream(operation.value()).filter(ManagementEndpointConfig::monitored)
                                .findFirst().orElse(null);
                        if (action != null) {
                            var user = SystemUtils.getCurUser();
                            if (user != null) request.setAttribute(AUDIT_EVENT,
                                    new Change(user.getId(), user.getDomainId(), action));
                        }
                    }
                    if (operation != null && operation.enforced()) {
                        var access = authorization.getObject();
                        try {
                            for (String id : operation.value()) {
                                if (operation.systemAdministrator()) access.requireSystemOrDomain(id);
                                else access.require(id);
                            }
                        } catch (RuntimeException failure) {
                            recordChange(request, false);
                            throw failure;
                        }
                    }
                }
                return true;
            }

            @Override
            public void afterCompletion(HttpServletRequest request, HttpServletResponse response, Object handler, Exception failure) {
                recordChange(request, failure == null && response.getStatus() < 400
                        && request.getAttribute(AUDIT_FAILED) == null);
            }
        }).addPathPatterns("/**");
    }

    private void recordChange(HttpServletRequest request, boolean success) {
        if (request.getAttribute(AUDIT_EVENT) instanceof Change change) {
            request.removeAttribute(AUDIT_EVENT);
            audit.record(request, "permission_change." + change.action(), success, change.actorId(), change.domainId(), null);
        }
    }
}
