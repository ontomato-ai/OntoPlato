package io.ontomato.dataengine.productstorage;

import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.*;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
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
 * Internal workbench endpoints for deployment-wide platform component package registrations
 * ({@code JAVA_PLATFORM_COMPONENT_PACKAGE_PATHS}).
 */
@RestController
@Owned
@RequestMapping("/internal/product-storage/platform-component-packages")
public class PlatformComponentPackageController {
    private final WorkbenchServiceAuthentication workbench;
    private final PlatformComponentPackageService service;

    PlatformComponentPackageController(
            WorkbenchServiceAuthentication workbench,
            PlatformComponentPackageService service) {
        this.workbench = workbench;
        this.service = service;
    }

    @PostMapping("/list")
    public ListResult list(HttpServletRequest request) {
        workbench.authenticate(request);
        return service.list();
    }

    @PostMapping("/get")
    public GetResult get(HttpServletRequest request, @RequestBody GetInput input) {
        workbench.authenticate(request);
        return service.get(input);
    }

    @PostMapping("/save")
    public GetResult save(HttpServletRequest request, @RequestBody SaveInput input) {
        workbench.authenticate(request);
        return service.save(input);
    }

    @PostMapping("/delete")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void delete(HttpServletRequest request, @RequestBody DeleteInput input) {
        workbench.authenticate(request);
        service.delete(input);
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
}
