package io.ontomato.dataengine.controller;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.JsonNode;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.sys.impl.DomainConfigImportService;
import io.ontomato.dataengine.service.sys.impl.DomainConfigImportService.ImportResult;
import io.ontomato.dataengine.service.sys.impl.DomainConfigImportService.ImportRequest;
import io.ontomato.dataengine.service.sys.impl.DomainConfigPackage.Refusal;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.service.audit.PlatformAuditClient;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import lombok.RequiredArgsConstructor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
@RequestMapping("/domain-config")
@RequiredArgsConstructor
public class DomainConfigController {
    private final SaTokenIdentityService identity;
    private final DomainMembershipSvc memberships;
    private final DomainConfigImportService imports;
    private PlatformAuditClient audit;

    @Autowired(required = false)
    public void setAuditClient(PlatformAuditClient audit) {
        this.audit = audit;
    }

    public record Metadata(String domainId, String userId, String productVersion) {}

    @GetMapping("/metadata")
    public R<Metadata> metadata(HttpServletRequest request) {
        User user = requireAdministrator(request);
        return R.ok(new Metadata(user.getDomainId(), user.getId(), System.getenv("ONTOMATO_PRODUCT_VERSION")));
    }

    @GetMapping("/snapshot")
    public R<JsonNode> snapshot(@RequestParam String kind, HttpServletRequest request) throws JsonProcessingException {
        User user = requireAdministrator(request);
        JsonNode result = imports.snapshot(user.getDomainId(), kind, language(request));
        if (audit != null) {
            audit.operationEvent("operation", "backup".equals(kind) ? "backup_export" : "release_export",
                    "success", request, Map.of("kind", kind, "resource", "domain-config"));
        }
        return R.ok(result);
    }

    @PostMapping("/preflight/version")
    public R<Void> preflightVersion(@RequestBody ImportRequest input, HttpServletRequest request) {
        requireTarget(input, request);
        imports.requireVersion(input.bundle(), language(request));
        return R.ok(null);
    }

    @PostMapping("/preflight")
    public R<Void> preflight(@RequestBody ImportRequest input, HttpServletRequest request) {
        User user = requireTarget(input, request);
        imports.preflight(input, user, language(request));
        return R.ok(null);
    }

    @PostMapping("/import")
    public R<ImportResult> replace(@RequestBody ImportRequest input, HttpServletRequest request) {
        User user = requireTarget(input, request);
        ImportResult result = imports.replace(input, user, language(request));
        if (audit != null) {
            audit.operationEvent("operation", "domain_config_import", "success", request,
                    Map.of("targetDomainId", input.targetDomainId()));
        }
        return R.ok(result);
    }

    private User requireTarget(ImportRequest input, HttpServletRequest request) {
        User user = requireAdministrator(request);
        if (!user.getDomainId().equals(input.targetDomainId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Configuration target must be the authenticated domain");
        return user;
    }

    private User requireAdministrator(HttpServletRequest request) {
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null
                || request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null)
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "A domain administrator credential is required");
        User user = identity.getCurrentUser();
        if (user == null || !user.isEnable())
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "A current user credential is required");
        identity.getCurrentCredentialExpiresAt();
        if (user.getDomainId() == null || SystemUtils.SUPER_ADMIN.equals(user.getId()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The built-in domain administrator is required");
        var membership = memberships.get(user.getId(), user.getDomainId());
        if (membership == null || !Objects.equals(1, membership.getIsAdmin()))
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "The built-in domain administrator is required");
        return user;
    }

    private static Locale language(HttpServletRequest request) {
        return request.getHeader(HttpHeaders.ACCEPT_LANGUAGE) == null ? Locale.SIMPLIFIED_CHINESE : request.getLocale();
    }

    @ExceptionHandler(ResponseStatusException.class)
    ResponseEntity<R<Void>> refusal(ResponseStatusException error) {
        return ResponseEntity.status(error.getStatusCode())
                .body(new R<>(false, error.getStatusCode().value(), error.getReason()));
    }

    @ExceptionHandler(HttpMessageNotReadableException.class)
    ResponseEntity<R<Void>> malformedRequest() {
        return refusal(new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid parameters!"));
    }

    @ExceptionHandler(Refusal.class)
    ResponseEntity<R<Void>> invalid(Refusal error) {
        return refusal(new ResponseStatusException(HttpStatus.BAD_REQUEST, error.getMessage()));
    }
}
