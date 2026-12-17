package io.ontomato.dataengine.productstorage;

import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.MarketAdoptInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.MarketDeleteInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.MarketSaveInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.MarketSaveResult;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;

/**
 * Internal transactional market endpoints for deployment-wide platform component packages.
 * Restricted to domainless super administrators with {@code market.change}.
 */
@RestController
@Owned
@RequestMapping("/internal/product-storage/platform-component-packages/market")
class MarketPlatformComponentPackageController {
    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final ManagementRequestAccess management;
    private final PlatformComponentPackageService service;

    MarketPlatformComponentPackageController(
            WorkbenchServiceAuthentication workbench,
            SaTokenIdentityService identity,
            ManagementRequestAccess management,
            PlatformComponentPackageService service) {
        this.workbench = workbench;
        this.identity = identity;
        this.management = management;
        this.service = service;
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/save")
    public MarketSaveResult save(HttpServletRequest request, @RequestBody MarketSaveInput input) {
        requireDeploymentMarketChange(request);
        return service.marketSave(input);
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/delete")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(HttpServletRequest request, @RequestBody MarketDeleteInput input) {
        requireDeploymentMarketChange(request);
        service.marketDelete(input);
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/adopt")
    public Installation adopt(HttpServletRequest request, @RequestBody MarketAdoptInput input) {
        requireDeploymentMarketChange(request);
        return service.marketAdopt(input);
    }

    @ExceptionHandler(PlatformComponentPackageService.Failure.class)
    ResponseEntity<Map<String, Object>> packageError(PlatformComponentPackageService.Failure failure) {
        return ResponseEntity.status(failure.status).body(failure.body());
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    ResponseEntity<Map<String, Object>> malformedRequest(Exception error) {
        return ResponseEntity.badRequest().body(Map.of(
                "code", "INVALID_REQUEST",
                "message", error.getMessage() == null ? "Invalid request." : error.getMessage()));
    }

    private void requireDeploymentMarketChange(HttpServletRequest request) {
        workbench.authenticate(request);
        if (request.getHeader(PreviewExecution.HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "BUILD_TEST_UNSUPPORTED",
                    "Market management is unavailable in preview");
        }
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null
                || request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "A current user credential is required");
        }
        management.requireSystemOrDomain(MarketInstallationController.CHANGE);
        if (identity.getCurrentUser().getDomainId() != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN",
                    "Deployment component package management requires a domainless super administrator");
        }
    }
}
