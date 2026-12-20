package io.ontomato.dataengine.productstorage;

import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import java.util.regex.Pattern;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;

@RestController
@Owned
@RequestMapping("/internal/product-storage/market-installations")
public class MarketInstallationController {
    public static final String READ = "market.read";
    public static final String CHANGE = "market.change";
    private static final Pattern EXECUTION_ENGINE_ID = Pattern.compile("^[a-z0-9][a-z0-9-]{0,62}$");

    @Component
    static final class Operations implements ManagementOperations.Contributor {
        @Override
        public List<ManagementOperations.Operation> managementOperations() {
            return List.of(
                    new ManagementOperations.Operation(READ, "View market installations", ManagementOperations.Access.READ),
                    new ManagementOperations.Operation(CHANGE, "Manage market installations", ManagementOperations.Access.CHANGE));
        }
    }

    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final ManagementRequestAccess management;
    private final MarketInstallationStore storage;

    MarketInstallationController(WorkbenchServiceAuthentication workbench, SaTokenIdentityService identity,
            ManagementRequestAccess management, MarketInstallationStore storage) {
        this.workbench = workbench;
        this.identity = identity;
        this.management = management;
        this.storage = storage;
    }

    public record Inventory(String domainId, List<MarketInstallationStore.Installation> installations) {}

    public record Access(String domainId, boolean canRead, boolean canChange,
                         List<MarketInstallationStore.Installation> installations) {}

    public record UpgradeInventory(String domainId, List<MarketInstallationStore.Installation> installations) {}

    public record ExecutionEngineUsageRequest(String engineId) {}

    public record ExecutionEngineUsageResponse(String engineId,
                                               List<MarketInstallationStore.ExecutionEngineAgentUsage> agents) {}

    @PostMapping("/access")
    public Access access(HttpServletRequest request) {
        authenticateMarketRequest(request);
        var decisions = management.systemOrDomainDecisions(List.of(READ, CHANGE));
        var domainId = decisions.user().getDomainId();
        var canRead = decisions.operations().get(READ).allowed();
        return new Access(domainId, canRead, decisions.operations().get(CHANGE).allowed(),
                canRead ? storage.list(domainId) : null);
    }

    @ManagementEndpoint(value = {READ, CHANGE}, enforced = false)
    @PostMapping("/dependency-inventory")
    public List<MarketInstallationStore.Installation> dependencyInventory(HttpServletRequest request) {
        authenticateMarketRequest(request);
        var decisions = management.systemOrDomainDecisions(List.of(READ, CHANGE));
        if (!decisions.operations().get(READ).allowed() && !decisions.operations().get(CHANGE).allowed()) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "MANAGEMENT_FORBIDDEN",
                    decisions.operations().get(READ).reason());
        }
        var domain = decisions.user().getDomainId();
        var local = storage.list(domain);
        return domain == null ? local : java.util.stream.Stream.concat(local.stream(), storage.list(null).stream()).toList();
    }

    @ManagementEndpoint(value = READ, enforced = false)
    @PostMapping("/list")
    public Inventory list(HttpServletRequest request) {
        var domainId = requireScope(request, READ);
        return new Inventory(domainId, storage.list(domainId));
    }

    /**
     * Read-only inventory for platform upgrade preflight. Scope is derived solely from the caller's credential:
     * a domain reader with market.read receives only its own domain installations;
     * a domainless super-admin receives deployment and all domain installations.
     */
    @ManagementEndpoint(value = READ, enforced = false)
    @PostMapping("/upgrade-inventory")
    public UpgradeInventory upgradeInventory(HttpServletRequest request,
            @RequestBody(required = false) Map<String, Object> body) {
        var domainId = requireScope(request, READ);
        if ((body != null && !body.isEmpty()) || request.getParameter("domainId") != null
                || request.getParameter("domainIds") != null) {
            throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST",
                    "Upgrade preflight scope is determined solely by the caller credential");
        }
        if (domainId == null) {
            return new UpgradeInventory(null, storage.listAll());
        }
        return new UpgradeInventory(domainId, storage.list(domainId));
    }

    /**
     * Cross-domain read-only lookup of agents explicitly configured to use a given execution engine.
     * Restricted strictly to domainless super-administrators; returns only identifiers and readable names.
     */
    @ManagementEndpoint(value = READ, enforced = false)
    @PostMapping("/execution-engine-usage")
    public ExecutionEngineUsageResponse executionEngineUsage(HttpServletRequest request,
            @RequestBody ExecutionEngineUsageRequest body) {
        var domainId = requireScope(request, READ);
        if (domainId != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN",
                    "Deployment-level administrator access is required");
        }
        var engineId = body != null ? body.engineId() : null;
        if (engineId == null || !EXECUTION_ENGINE_ID.matcher(engineId).matches()) {
            throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST",
                    "A valid execution engine identifier is required");
        }
        return new ExecutionEngineUsageResponse(engineId, storage.findAgentsUsingExecutionEngine(engineId));
    }

    @ManagementEndpoint(value = READ, enforced = false)
    @PostMapping("/{instanceId}/get")
    public MarketInstallationStore.Installation get(HttpServletRequest request, @PathVariable("instanceId") UUID instanceId) {
        return storage.get(requireScope(request, READ), instanceId);
    }

    @ManagementEndpoint(value = CHANGE, enforced = false)
    @PostMapping("/create")
    @ResponseStatus(HttpStatus.CREATED)
    public MarketInstallationStore.Installation create(HttpServletRequest request,
            @RequestBody MarketInstallationStore.Installation input) {
        requireWriteScope(request, input);
        return storage.createFromWorkbench(input);
    }

    @ManagementEndpoint(value = CHANGE, enforced = false)
    @PostMapping("/update")
    public MarketInstallationStore.Installation update(HttpServletRequest request,
            @RequestBody MarketInstallationStore.Installation input) {
        requireWriteScope(request, input);
        return storage.updateFromWorkbench(input);
    }

    @ManagementEndpoint(value = CHANGE, enforced = false)
    @PostMapping("/{instanceId}/delete")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(HttpServletRequest request, @PathVariable("instanceId") UUID instanceId) {
        storage.deleteFromWorkbench(requireScope(request, CHANGE), instanceId);
    }

    @ExceptionHandler({HttpMessageNotReadableException.class, MethodArgumentTypeMismatchException.class})
    ResponseEntity<Map<String, String>> invalidRequest() {
        return ResponseEntity.badRequest().body(Map.of("code", "INVALID_REQUEST", "message", "Invalid installation request"));
    }

    private void requireWriteScope(HttpServletRequest request, MarketInstallationStore.Installation input) {
        if (!Objects.equals(requireScope(request, CHANGE), input.domainId())) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "Installation scope must match the credential");
        }
    }

    private String requireScope(HttpServletRequest request, String operation) {
        authenticateMarketRequest(request);
        management.requireSystemOrDomain(operation);
        return identity.getCurrentUser().getDomainId();
    }

    private void authenticateMarketRequest(HttpServletRequest request) {
        workbench.authenticate(request);
        if (request.getHeader(PreviewExecution.HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "BUILD_TEST_UNSUPPORTED",
                    "Market management is unavailable in preview");
        }
        if (request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "A current user credential is required");
        }
    }
}
