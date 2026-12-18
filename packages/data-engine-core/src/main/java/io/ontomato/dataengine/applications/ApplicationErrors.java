package io.ontomato.dataengine.applications;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Denied;
import io.ontomato.dataengine.productstorage.GovernedProductStorageService.Conflict;
import java.util.Map;
import org.slf4j.LoggerFactory;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;
import org.springframework.web.server.ResponseStatusException;
/** Preserve HTTP refusal semantics for browser and gateway requests. */
@Order(Ordered.HIGHEST_PRECEDENCE + 10)
@RestControllerAdvice(basePackageClasses=ApplicationController.class)
public class ApplicationErrors {
    @ExceptionHandler(Exception.class)
    public ResponseEntity<?> error(Exception error) {
        if (error instanceof Conflict conflict)
            return ResponseEntity.status(conflict.status()).body(conflict.body());
        if (error instanceof PlatformRefusalException refusal)
            return ResponseEntity.status(refusal.getStatusCode()).body(BaseControllerAdvice.platformRefusalBody(refusal));
        if (error instanceof Denied denied)
            return ResponseEntity.status(denied.getStatusCode()).body(BaseControllerAdvice.managementDeniedBody(denied));
        if (error instanceof ResponseStatusException refusal)
            return ResponseEntity.status(refusal.getStatusCode()).body(Map.of("message",String.valueOf(refusal.getReason())));
        if (error instanceof org.springframework.http.converter.HttpMessageNotReadableException || error instanceof IllegalArgumentException)
            return ResponseEntity.badRequest().body(Map.of("message",String.valueOf(error.getMessage())));
        LoggerFactory.getLogger(ApplicationErrors.class).error("Application request failed",error);
        return ResponseEntity.internalServerError().body(Map.of("message","Application request failed"));
    }
}
