package io.ontomato.dataengine.taxis;

import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import jakarta.servlet.http.HttpServletRequest;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;

/** Resolve the built-in entry against the current domain. Execution still requires Action admission. */
@Owned
@RestController
public class TaxisApplication {
    private final ApplicationCatalog applications;
    private final Optional<TaxisBridge> bridge;
    private final BusinessConfigService settings;
    private final SaTokenIdentityService identity;
    private final ManagementRequestAccess management;
    private final ActionAuthorization authorization;
    private final ActionDao actions;
    private final FunctionDao functions;

    public TaxisApplication(ApplicationCatalog applications, Optional<TaxisBridge> bridge,
            BusinessConfigService settings, SaTokenIdentityService identity, ManagementRequestAccess management,
            ActionAuthorization authorization, ActionDao actions, FunctionDao functions) {
        this.applications = applications;
        this.bridge = bridge;
        this.settings = settings;
        this.identity = identity;
        this.management = management;
        this.authorization = authorization;
        this.actions = actions;
        this.functions = functions;
    }

    public record Access(boolean configured, boolean installed, boolean canInstall, Map<String, String> actions) {}

    @PostMapping("/taxis/access")
    public Access access(HttpServletRequest request) {
        identity.requireQueryAccess();
        var user = identity.getCurrentUser();
        applications.resolveEntry("taxis", "taxis", user);
        String domain = user.getDomainId();
        if (bridge.isEmpty() || !bridge.get().enabled(domain))
            return new Access(false, false, false, Map.of());

        var executor = bridge.get();
        boolean installed = TaxisInstaller.installed(settings.get(domain), executor.site(domain));
        if (PreviewExecution.isPreview(request)) return new Access(true, installed, false, Map.of());
        var subject = authorization.subject(user);
        if (!installed) {
            boolean canInstall = subject.roles().administrator() && management.systemOrDomainDecisions(List.of("taxis.install"))
                    .operations().get("taxis.install").allowed();
            return new Access(true, false, canInstall, Map.of());
        }
        var allowed = new LinkedHashMap<String, String>();
        for (String operation : TaxisBridge.OPERATIONS) {
            String id = TaxisBridge.id(domain, operation);
            var row = actions.queryById(id);
            if (row == null) continue;
            var action = (Action) row[0];
            action.setFunction(functions.queryById((String) row[1]));
            if (executor.supports(action) && authorization.standalone(subject, action, ExecutionTarget.LIVE).admitted())
                allowed.put(operation, id);
        }
        return new Access(true, true, false, allowed);
    }
}
