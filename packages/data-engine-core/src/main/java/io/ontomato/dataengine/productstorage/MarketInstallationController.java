package io.ontomato.dataengine.productstorage;

import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationSubjects;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import java.util.Objects;
import java.util.UUID;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.method.annotation.MethodArgumentTypeMismatchException;
import java.util.Map;

@RestController
@Owned
@RequestMapping("/internal/product-storage/market-installations")
public class MarketInstallationController {
    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final AuthorizationSubjects authorization;
    private final MarketInstallationStore storage;

    MarketInstallationController(WorkbenchServiceAuthentication workbench, SaTokenIdentityService identity,
            AuthorizationSubjects authorization, MarketInstallationStore storage) {
        this.workbench = workbench;
        this.identity = identity;
        this.authorization = authorization;
        this.storage = storage;
    }

    public record Inventory(String domainId, List<MarketInstallationStore.Installation> installations) {}

    @PostMapping("/list")
    public Inventory list(HttpServletRequest request) {
        var domainId = requireScope(request);
        return new Inventory(domainId, storage.list(domainId));
    }

    @PostMapping("/{instanceId}/get")
    public MarketInstallationStore.Installation get(HttpServletRequest request, @PathVariable("instanceId") UUID instanceId) {
        return storage.get(requireScope(request), instanceId);
    }

    @PostMapping("/create")
    @ResponseStatus(HttpStatus.CREATED)
    public MarketInstallationStore.Installation create(HttpServletRequest request,
            @RequestBody MarketInstallationStore.Installation input) {
        validateWrite(request, input);
        return storage.create(input);
    }

    @PostMapping("/update")
    public MarketInstallationStore.Installation update(HttpServletRequest request,
            @RequestBody MarketInstallationStore.Installation input) {
        validateWrite(request, input);
        return storage.update(input);
    }

    @PostMapping("/{instanceId}/delete")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(HttpServletRequest request, @PathVariable("instanceId") UUID instanceId) {
        storage.delete(requireScope(request), instanceId);
    }

    @ExceptionHandler({HttpMessageNotReadableException.class, MethodArgumentTypeMismatchException.class})
    ResponseEntity<Map<String, String>> invalidRequest() {
        return ResponseEntity.badRequest().body(Map.of("code", "INVALID_REQUEST", "message", "Invalid installation request"));
    }

    private void validateWrite(HttpServletRequest request, MarketInstallationStore.Installation input) {
        if (!Objects.equals(requireScope(request), input.domainId())) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "Installation scope must match the credential");
        }
        var facts = input.facts();
        if (input.instanceId() == null || facts == null || missing(facts.id()) || missing(facts.version())
                || missing(facts.platformRange()) || missing(facts.checksum()) || missing(facts.sourceLevel())
                || missing(facts.acquisition()) || facts.inputs() == null || facts.products() == null
                || facts.products().isEmpty() || facts.grants() == null) {
            throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", "Incomplete installation facts");
        }
    }

    private static boolean missing(String value) {
        return value == null || value.isBlank();
    }

    private String requireScope(HttpServletRequest request) {
        workbench.authenticate(request);
        if (request.getHeader(PreviewExecution.HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "BUILD_TEST_UNSUPPORTED",
                    "Market management is unavailable in preview");
        }
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null
                || request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "A current user credential is required");
        }
        var user = identity.getCurrentUser();
        if (user == null || !user.isEnable()) {
            throw new PlatformRefusalException(HttpStatus.UNAUTHORIZED, "UNAUTHORIZED", "A current user credential is required");
        }
        identity.getCurrentCredentialExpiresAt();
        var domain = user.getDomainId();
        if (SystemUtils.SUPER_ADMIN.equals(user.getId()) && domain == null) return null;
        if (domain != null && authorization.resolveRoles(domain, identity.workbenchSubjectId(user)).administrator()) {
            return domain;
        }
        throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "Market installation requires administrator access");
    }
}
