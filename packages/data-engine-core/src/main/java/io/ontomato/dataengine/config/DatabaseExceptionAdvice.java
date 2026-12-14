package io.ontomato.dataengine.config;

import io.ontomato.dataengine.logging.ServiceLogContext;
import jakarta.servlet.http.HttpServletRequest;
import java.sql.SQLException;
import java.util.LinkedHashMap;
import java.util.Map;
import lombok.extern.slf4j.Slf4j;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.lang.Nullable;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

/**
 * Single highest-priority boundary that redacts database exceptions across all controllers before
 * scoped or fallback advices run, keeping SQL and schema details in server logs only.
 */
@Slf4j
@Order(Ordered.HIGHEST_PRECEDENCE)
@RestControllerAdvice(basePackages = { "io.ontomato.dataengine" })
public class DatabaseExceptionAdvice {

    public static final String DATABASE_ERROR_CODE = "DATABASE_ERROR";

    @ExceptionHandler({ DataAccessException.class, SQLException.class })
    public ResponseEntity<Map<String, Object>> handleDatabaseException(
            Exception exception, @Nullable HttpServletRequest request) {
        String correlationId = resolveCorrelationId(request);
        log.error("Database access error [correlationId={}]: {}", correlationId, exception.getMessage(), exception);
        var body = new LinkedHashMap<String, Object>();
        body.put("code", DATABASE_ERROR_CODE);
        if (correlationId != null && !correlationId.isBlank()) {
            body.put("correlationId", correlationId);
        }
        return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR).body(body);
    }

    @Nullable
    private static String resolveCorrelationId(@Nullable HttpServletRequest request) {
        String correlationId = ServiceLogContext.capture().get("correlationId");
        if (correlationId != null && !correlationId.isBlank()) {
            return correlationId;
        }
        if (request != null) {
            String header = request.getHeader("X-Correlation-Id");
            if (header != null && !header.isBlank()) {
                return header.trim();
            }
        }
        return null;
    }
}
