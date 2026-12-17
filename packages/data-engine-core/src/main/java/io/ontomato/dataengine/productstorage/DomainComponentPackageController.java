package io.ontomato.dataengine.productstorage;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationShareLinks;
import io.ontomato.dataengine.productstorage.DomainComponentPackageService.*;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.http.HttpHeaders;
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
 * Internal workbench endpoints for domain-scoped component packages
 * ({@code JAVA_COMPONENT_PACKAGE_PATHS}).
 */
@RestController
@Owned
@RequestMapping("/internal/product-storage/component-packages")
public class DomainComponentPackageController {
    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final AuthorizationService authorization;
    private final DomainComponentPackageService service;
    private final ObjectMapper json;
    private final ApplicationShareLinks shares;

    DomainComponentPackageController(
            WorkbenchServiceAuthentication workbench,
            SaTokenIdentityService identity,
            AuthorizationService authorization,
            DomainComponentPackageService service,
            ObjectMapper json, ApplicationShareLinks shares) {
        this.workbench = workbench;
        this.identity = identity;
        this.authorization = authorization;
        this.service = service;
        this.json = json;
        this.shares = shares;
    }

    @PostMapping("/list")
    public PackageListResult list(HttpServletRequest request, @RequestBody PackageListInput input) {
        workbench.authenticate(request);
        if (input == null || blank(input.domainId())) {
            throw DomainComponentPackageService.invalidRequest("A domainId is required.");
        }
        actor(request, input.domainId());
        return service.list(input.domainId());
    }

    @ManagementEndpoint(value = {ObjectSave.COMPONENT}, enforced = false)
    @PostMapping("/prepare")
    public PrepareResult prepare(HttpServletRequest request, @RequestBody PrepareInput input) {
        workbench.authenticate(request);
        if (input == null || blank(input.domainId())) {
            throw DomainComponentPackageService.invalidRequest("A domainId is required.");
        }
        return service.prepare(input, actor(request, input.domainId()));
    }

    @ManagementEndpoint(value = {ObjectSave.COMPONENT}, enforced = false)
    @PostMapping("/save")
    public PackageSummary save(
            HttpServletRequest request,
            @RequestPart(value = "metadata", required = false) MultipartFile metadataPart,
            @RequestPart(value = "files", required = false) List<MultipartFile> fileParts) throws IOException {
        workbench.authenticate(request);
        if (PreviewExecution.isPreview(request)) {
            throw new PreviewExecution.Refused();
        }
        if (metadataPart == null) {
            throw DomainComponentPackageService.invalidRequest("Multipart part 'metadata' is required.");
        }
        SaveMetadata metadata;
        try {
            metadata = json.readValue(new String(metadataPart.getBytes(), StandardCharsets.UTF_8), SaveMetadata.class);
        } catch (JsonProcessingException e) {
            throw DomainComponentPackageService.invalidRequest("Invalid save metadata JSON: " + e.getOriginalMessage());
        }
        if (metadata == null || blank(metadata.domainId())) {
            throw DomainComponentPackageService.invalidRequest("A domainId is required.");
        }
        var subject = actor(request, metadata.domainId());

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
        return service.save(metadata, files, subject);
    }

    @PostMapping("/delete")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(HttpServletRequest request, @RequestBody DeleteInput input) {
        workbench.authenticate(request);
        if (PreviewExecution.isPreview(request)) {
            throw new PreviewExecution.Refused();
        }
        if (input == null || blank(input.domainId())) {
            throw DomainComponentPackageService.invalidRequest("A domainId is required.");
        }
        service.delete(input, actor(request, input.domainId()));
    }

    @PostMapping("/resolve")
    public ResolveResult resolve(HttpServletRequest request, @RequestBody ResolveInput input) {
        workbench.authenticate(request);
        if (input == null || blank(input.domainId())) {
            throw DomainComponentPackageService.invalidRequest("A domainId is required.");
        }
        return service.resolve(input, readActor(request, input.domainId()));
    }

    @PostMapping("/asset")
    public ResponseEntity<byte[]> asset(HttpServletRequest request, @RequestBody AssetInput input) {
        workbench.authenticate(request);
        if (input == null || blank(input.domainId())) {
            throw DomainComponentPackageService.invalidRequest("A domainId is required.");
        }
        var asset = service.asset(input, readActor(request, input.domainId()));
        return ResponseEntity.ok()
                .contentType(asset.contentType())
                .header(HttpHeaders.CACHE_CONTROL, "private, no-store")
                .header("X-Content-Type-Options", "nosniff")
                .body(asset.bytes());
    }

    @ExceptionHandler(DomainComponentPackageService.Failure.class)
    ResponseEntity<Map<String, Object>> packageError(DomainComponentPackageService.Failure failure) {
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

    private SubjectContext readActor(HttpServletRequest request, String domainId) {
        if (request.getHeader(ApplicationShareLinks.HEADER) == null) return actor(request, domainId);
        var share = shares.resolve(request);
        if (!domainId.equals(share.domainId()))
            throw new Failure(HttpStatus.FORBIDDEN, "FORBIDDEN", "The component package must be in the shared domain.", null);
        return share.subject();
    }

    private SubjectContext actor(HttpServletRequest request, String domainId) {
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null) {
            throw new Failure(HttpStatus.UNAUTHORIZED, "UNAUTHORIZED", "Normal user authentication is required.", null);
        }
        var user = identity.getCurrentUser();
        if (user == null || !user.isEnable() || blank(user.getId()) || blank(user.getDomainId())) {
            throw new Failure(HttpStatus.UNAUTHORIZED, "UNAUTHORIZED", "An active user in a domain is required.", null);
        }
        if (!domainId.equals(user.getDomainId())) {
            throw new Failure(HttpStatus.FORBIDDEN, "FORBIDDEN", "The component package must be in your domain.", null);
        }
        return authorization.resolveSubject(new VerifiedIdentity(domainId, identity.workbenchSubjectId(user),
                QueryGrantService.limit(request))).withJavaUserId(user.getId());
    }

    private static boolean blank(String value) {
        return value == null || value.isBlank();
    }
}
