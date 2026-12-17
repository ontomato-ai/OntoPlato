package io.ontomato.dataengine.controller.sys;

import com.fasterxml.jackson.core.JsonProcessingException;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.plugins.MarketPluginDirectory;
import io.ontomato.dataengine.plugins.MarketPluginDirectory.AdoptableDirectory;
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
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.AdoptInput;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.AdoptPreflightInput;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.AdoptPreflightResult;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.Failure;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.PreflightInput;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.PreflightResult;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.RuntimeReport;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.SaveInput;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.SaveResult;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginMarketService.UninstallPreflightResult;
import jakarta.servlet.http.HttpServletRequest;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.UUID;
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
import org.springframework.web.multipart.MaxUploadSizeExceededException;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.multipart.support.MissingServletRequestPartException;

/**
 * Internal deployment-scoped market endpoints for Java identity plugins.
 * Restricted to domainless super administrators.
 */
@RestController
@Owned
@RequestMapping("/internal/platform/identity-plugins/market")
public class MarketIdentityPluginController {
    private final WorkbenchServiceAuthentication workbench;
    private final SaTokenIdentityService identity;
    private final ManagementRequestAccess management;
    private final IdentityPluginMarketService service;
    private final ObjectMapper json;

    public MarketIdentityPluginController(
            WorkbenchServiceAuthentication workbench,
            SaTokenIdentityService identity,
            ManagementRequestAccess management,
            IdentityPluginMarketService service,
            ObjectMapper json) {
        this.workbench = workbench;
        this.identity = identity;
        this.management = management;
        this.service = service;
        this.json = json;
    }

    public record InstanceRequest(UUID instanceId) {}

    public record AdoptableResponse(List<AdoptableDirectory> assets) {}

    @ManagementEndpoint(value = MarketInstallationController.READ, enforced = false)
    @PostMapping("/runtime")
    public RuntimeReport runtime(HttpServletRequest request) {
        requireDeploymentMarket(request, MarketInstallationController.READ);
        return service.runtimeReport();
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/adoptable")
    public AdoptableResponse adoptable(HttpServletRequest request) {
        requireDeploymentMarket(request, MarketInstallationController.CHANGE);
        return new AdoptableResponse(service.listAdoptable());
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/preflight")
    public PreflightResult preflight(
            HttpServletRequest request,
            @RequestPart(value = "metadata", required = false) MultipartFile metadataPart,
            @RequestPart(value = "files", required = false) List<MultipartFile> fileParts) throws IOException {
        requireDeploymentMarket(request, MarketInstallationController.CHANGE);
        PreflightInput input = readMetadata(metadataPart, PreflightInput.class);
        return service.preflight(input, readUploadedFiles(fileParts));
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/save")
    public SaveResult save(
            HttpServletRequest request,
            @RequestPart(value = "metadata", required = false) MultipartFile metadataPart,
            @RequestPart(value = "files", required = false) List<MultipartFile> fileParts) throws IOException {
        requireDeploymentMarket(request, MarketInstallationController.CHANGE);
        SaveInput input = readMetadata(metadataPart, SaveInput.class);
        return service.marketSave(input, readUploadedFiles(fileParts));
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/uninstall-preflight")
    public UninstallPreflightResult uninstallPreflight(
            HttpServletRequest request,
            @RequestBody InstanceRequest body) {
        requireDeploymentMarket(request, MarketInstallationController.CHANGE);
        return service.preflightUninstall(body == null ? null : body.instanceId());
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/delete")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(HttpServletRequest request, @RequestBody InstanceRequest body) {
        requireDeploymentMarket(request, MarketInstallationController.CHANGE);
        service.marketDelete(body == null ? null : body.instanceId());
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/adopt-preflight")
    public AdoptPreflightResult adoptPreflight(
            HttpServletRequest request,
            @RequestBody AdoptPreflightInput input) {
        requireDeploymentMarket(request, MarketInstallationController.CHANGE);
        return service.preflightAdopt(input);
    }

    @ManagementEndpoint(value = MarketInstallationController.CHANGE, enforced = false)
    @PostMapping("/adopt")
    public Installation adopt(HttpServletRequest request, @RequestBody AdoptInput input) {
        requireDeploymentMarket(request, MarketInstallationController.CHANGE);
        return service.marketAdopt(input);
    }

    @ExceptionHandler(Failure.class)
    ResponseEntity<Map<String, Object>> pluginFailure(Failure failure) {
        return ResponseEntity.status(failure.status).body(failure.body());
    }

    @ExceptionHandler(MaxUploadSizeExceededException.class)
    ResponseEntity<Map<String, Object>> uploadTooLarge(MaxUploadSizeExceededException error) {
        return ResponseEntity.status(HttpStatus.PAYLOAD_TOO_LARGE).body(Map.of(
                "code", "UPLOAD_TOO_LARGE",
                "message", "Identity plugin upload exceeds the configured server size limit."));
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

    private <T> T readMetadata(MultipartFile part, Class<T> type) throws IOException {
        if (part == null) {
            throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST",
                    "Multipart part 'metadata' is required.");
        }
        try {
            return json.readValue(new String(part.getBytes(), StandardCharsets.UTF_8), type);
        } catch (JsonProcessingException e) {
            throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST",
                    "Invalid metadata JSON: " + e.getOriginalMessage());
        }
    }

    private static Map<String, byte[]> readUploadedFiles(List<MultipartFile> parts) throws IOException {
        if (parts == null || parts.isEmpty()) {
            throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST",
                    "At least one plugin file is required.");
        }
        Map<String, byte[]> files = new LinkedHashMap<>();
        long totalBytes = 0L;
        for (MultipartFile part : parts) {
            String path = part.getOriginalFilename();
            if (!MarketPluginDirectory.isValidRelativeFilePath(path)) {
                throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST",
                        "Invalid plugin file path: " + path);
            }
            byte[] bytes = part.getBytes();
            totalBytes += bytes.length;
            if (totalBytes > MarketPluginDirectory.MAX_PACKAGE_BYTES) {
                throw new PlatformRefusalException(HttpStatus.PAYLOAD_TOO_LARGE, "UPLOAD_TOO_LARGE",
                        "Identity plugin upload exceeds the 256 MiB market package limit.");
            }
            if (files.put(path, bytes) != null) {
                throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST",
                        "Duplicate plugin file: " + path);
            }
        }
        return files;
    }

    private void requireDeploymentMarket(HttpServletRequest request, String operation) {
        workbench.authenticate(request);
        if (request.getHeader(PreviewExecution.HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.UNPROCESSABLE_ENTITY, "BUILD_TEST_UNSUPPORTED",
                    "Market management is unavailable in preview");
        }
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null
                || request.getHeader(OntologyAgentAccess.AGENT_EXECUTION_HEADER) != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN",
                    "A current user credential is required");
        }
        management.requireSystemOrDomain(operation);
        if (identity.getCurrentUser().getDomainId() != null) {
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "FORBIDDEN",
                    "Deployment identity plugin management requires a domainless super administrator");
        }
    }
}
