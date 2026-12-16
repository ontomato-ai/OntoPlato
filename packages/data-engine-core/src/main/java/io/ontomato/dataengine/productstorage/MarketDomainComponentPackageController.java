package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.productstorage.DomainComponentPackageService.Failure;
import io.ontomato.dataengine.productstorage.DomainComponentPackageService.MarketAdoptInput;
import io.ontomato.dataengine.productstorage.DomainComponentPackageService.MarketDeleteInput;
import io.ontomato.dataengine.productstorage.DomainComponentPackageService.MarketSaveMetadata;
import io.ontomato.dataengine.productstorage.DomainComponentPackageService.MarketSaveResult;
import io.ontomato.dataengine.productstorage.MarketInstallationStore.Installation;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.agent.OntologyAgentAccess;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.MissingServletRequestParameterException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestPart;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.multipart.support.MissingServletRequestPartException;

/**
 * Internal transactional market endpoints for domain-scoped component packages.
 */
@RestController
@Owned
@RequestMapping("/internal/product-storage/component-packages/market")
class MarketDomainComponentPackageController {
    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final ManagementRequestAccess management;
    private final AuthorizationService authorization;
    private final DomainComponentPackageService service;
    private final ObjectMapper json;

    MarketDomainComponentPackageController(
            WorkbenchServiceAuthentication workbench,
            SaTokenIdentityService identity,
            ManagementRequestAccess management,
            AuthorizationService authorization,
            DomainComponentPackageService service,
            ObjectMapper json) {
        this.workbench = workbench;
        this.identity = identity;
        this.management = management;
        this.authorization = authorization;
        this.service = service;
        this.json = json;
    }

    @ManagementEndpoint(value = {MarketInstallationController.CHANGE, ObjectSave.COMPONENT}, enforced = false)
    @PostMapping("/save")
    public MarketSaveResult save(
            HttpServletRequest request,
            @RequestPart(value = "metadata", required = false) MultipartFile metadataPart,
            @RequestPart(value = "files", required = false) List<MultipartFile> fileParts) throws IOException {
        if (metadataPart == null) {
            throw DomainComponentPackageService.invalidRequest("Multipart part 'metadata' is required.");
        }
        MarketSaveMetadata metadata;
        try {
            metadata = json.readValue(new String(metadataPart.getBytes(), StandardCharsets.UTF_8), MarketSaveMetadata.class);
        } catch (JsonProcessingException e) {
            throw DomainComponentPackageService.invalidRequest("Invalid save metadata JSON: " + e.getOriginalMessage());
        }
        if (metadata == null || blank(metadata.domainId())) {
            throw DomainComponentPackageService.invalidRequest("A domainId is required.");
        }
        var subject = marketActor(request, metadata.domainId());

        if (fileParts == null || fileParts.isEmpty()) {
            throw DomainComponentPackageService.packageInvalid("At least one package file is required.");
        }
        var files = new LinkedHashMap<String, byte[]>();
        for (var part : fileParts) {
            String path = part.getOriginalFilename();
            if (!DomainComponentPackageService.isValidRelativePath(path)) {
                throw DomainComponentPackageService.packageInvalid("Invalid package file path: " + path);
            }
            if (files.put(path, part.getBytes()) != null) {
                throw DomainComponentPackageService.packageInvalid("Duplicate package file: " + path);
            }
        }
        return service.marketSave(metadata, files, subject);
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/delete")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(HttpServletRequest request, @RequestBody MarketDeleteInput input) {
        if (input == null || blank(input.domainId())) {
            throw DomainComponentPackageService.invalidRequest("A domainId is required.");
        }
        service.marketDelete(input, marketActor(request, input.domainId()));
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/adopt")
    public Installation adopt(HttpServletRequest request, @RequestBody MarketAdoptInput input) {
        if (input == null || blank(input.domainId())) {
            throw DomainComponentPackageService.invalidRequest("A domainId is required.");
        }
        return service.marketAdopt(input, marketActor(request, input.domainId()));
    }

    @ExceptionHandler(Failure.class)
    ResponseEntity<Map<String, Object>> packageError(Failure failure) {
        return ResponseEntity.status(failure.status).body(failure.body());
    }

    @ExceptionHandler({
            HttpMessageNotReadableException.class,
            MissingServletRequestPartException.class,
            MissingServletRequestParameterException.class
    })
    ResponseEntity<Map<String, Object>> malformedRequest(Exception error) {
        return ResponseEntity.badRequest().body(Map.of(
                "code", "INVALID_REQUEST",
                "message", error.getMessage() == null ? "Invalid request." : error.getMessage()));
    }

    private SubjectContext marketActor(HttpServletRequest request, String domainId) {
        workbench.authenticate(request);
        if (request.getHeader(PreviewExecution.HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "BUILD_TEST_UNSUPPORTED",
                    "Market management is unavailable in preview");
        }
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null
                || request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN", "A current user credential is required");
        }
        var user = management.require(MarketInstallationController.CHANGE);
        if (!domainId.equals(user.getDomainId())) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN",
                    "The component package must be in your domain.");
        }
        return authorization.resolveSubject(new VerifiedIdentity(domainId, identity.workbenchSubjectId(user),
                AuthorizationService.CredentialLimit.UNRESTRICTED)).withJavaUserId(user.getId());
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }
}
