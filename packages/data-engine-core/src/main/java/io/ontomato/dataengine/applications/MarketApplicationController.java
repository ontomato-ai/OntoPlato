package io.ontomato.dataengine.applications;

import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.MarketInstallationController;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

@RestController
@Owned
@RequestMapping("/internal/platform/applications/{id}/market")
class MarketApplicationController {
    private final MarketApplicationService service;
    private final WorkbenchServiceAuthentication workbench;
    private final ManagementRequestAccess management;
    private final SaTokenIdentityService identity;

    MarketApplicationController(MarketApplicationService service, WorkbenchServiceAuthentication workbench,
            ManagementRequestAccess management, SaTokenIdentityService identity) {
        this.service = service;
        this.workbench = workbench;
        this.management = management;
        this.identity = identity;
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/relocate")
    public ApplicationRelocation.Plan relocate(@PathVariable("id") String id, @RequestBody MarketApplicationService.Relocation input,
            HttpServletRequest request) {
        return service.relocate(id, input, marketActor(request));
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/prepare")
    public com.alibaba.fastjson2.JSONObject prepare(@PathVariable("id") String id, @RequestBody MarketApplicationService.Prepared input,
            HttpServletRequest request) {
        return service.prepare(id, input, marketActor(request));
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/publish")
    public Installation publish(@PathVariable("id") String id, @RequestBody MarketApplicationService.Publication input,
            HttpServletRequest request) {
        return service.publish(id, input, marketActor(request));
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/uninstall-preflight")
    public List<MarketApplicationService.Use> uninstallPreflight(@PathVariable("id") String id, HttpServletRequest request) {
        return service.uninstallReferences(id, marketActor(request));
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/uninstall")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void uninstall(@PathVariable("id") String id, HttpServletRequest request) {
        service.uninstall(id, marketActor(request));
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/local-maintenance")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void transfer(@PathVariable("id") String id, HttpServletRequest request) {
        service.transfer(id, marketActor(request));
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/adopt")
    public Installation adopt(@PathVariable("id") String id, @RequestBody MarketApplicationService.Adoption input,
            HttpServletRequest request) {
        return service.adopt(id, input, marketActor(request));
    }

    @PostMapping("/export-dependencies")
    public List<Installation> exportDependencies(@PathVariable("id") String id,
            @RequestBody MarketApplicationService.ExportDependencies input, HttpServletRequest request) {
        requireInteractiveWorkbench(request);
        return service.exportDependencies(id, input, identity.getCurrentUser());
    }

    private User marketActor(HttpServletRequest request) {
        requireInteractiveWorkbench(request);
        return management.require(MarketInstallationController.CHANGE);
    }

    private void requireInteractiveWorkbench(HttpServletRequest request) {
        workbench.authenticate(request);
        if (request.getHeader(PreviewExecution.HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "BUILD_TEST_UNSUPPORTED",
                    "Market management is unavailable in preview");
        }
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null
                || request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "A current user credential is required");
        }
    }
}
