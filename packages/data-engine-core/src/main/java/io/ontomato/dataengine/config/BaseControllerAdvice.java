package io.ontomato.dataengine.config;

import java.io.InputStream;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.sql.SQLException;
import java.util.Collections;
import java.util.IdentityHashMap;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;

import org.springframework.core.MethodParameter;
import org.springframework.dao.DataAccessException;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.http.server.ServerHttpRequest;
import org.springframework.http.server.ServerHttpResponse;
import org.springframework.lang.NonNull;
import org.springframework.lang.Nullable;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.server.ResponseStatusException;
import org.springframework.web.servlet.mvc.method.annotation.ResponseBodyAdvice;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.exception.CoreException;
import io.ontomato.dataengine.logging.ServiceLogContext;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Denied;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginException;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import lombok.extern.slf4j.Slf4j;

@Slf4j
@Component
@ControllerAdvice(basePackages = { "io.ontomato.dataengine" })
public class BaseControllerAdvice implements ResponseBodyAdvice<Object> {

    /**
     * Exceptions from the framework itself are assumed to be safe to show to the user directly
     * 
     * @param request
     * @param response
     * @param exception
     */
    public static final String DATABASE_ERROR_CODE = "DATABASE_ERROR";

    public static boolean isDatabaseException(@Nullable Throwable throwable) {
        if (throwable == null) {
            return false;
        }
        Set<Throwable> visited = Collections.newSetFromMap(new IdentityHashMap<>());
        Throwable current = throwable;
        while (current != null && visited.add(current)) {
            if (current instanceof DataAccessException
                    || current instanceof SQLException
                    || isPersistenceException(current)) {
                return true;
            }
            current = current.getCause();
        }
        return false;
    }

    private static boolean isPersistenceException(Throwable throwable) {
        for (Class<?> type = throwable.getClass(); type != null; type = type.getSuperclass()) {
            String name = type.getName();
            if ("jakarta.persistence.PersistenceException".equals(name)
                    || "javax.persistence.PersistenceException".equals(name)) {
                return true;
            }
        }
        return false;
    }

    public static ResponseEntity<Map<String, Object>> databaseErrorResponse(
            Throwable exception, @Nullable HttpServletRequest request) {
        String correlationId = resolveCorrelationId(request);
        log.error("Database access error [correlationId={}]: {}", correlationId, exception.getMessage(), exception);
        return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR).body(databaseErrorBody(correlationId));
    }

    private static Map<String, Object> databaseErrorBody(@Nullable String correlationId) {
        var body = new LinkedHashMap<String, Object>();
        body.put("code", DATABASE_ERROR_CODE);
        if (correlationId != null && !correlationId.isBlank()) {
            body.put("correlationId", correlationId);
        }
        return body;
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

    private void writeDatabaseErrorResponse(
            HttpServletResponse response, Throwable exception, @Nullable HttpServletRequest request) {
        String correlationId = resolveCorrelationId(request);
        log.error("Database access error [correlationId={}]: {}", correlationId, exception.getMessage(), exception);
        response.setCharacterEncoding(StandardCharsets.UTF_8.toString());
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setStatus(HttpStatus.INTERNAL_SERVER_ERROR.value());
        try (PrintWriter pw = response.getWriter()) {
            pw.write(JSON.toJSONString(databaseErrorBody(correlationId)));
            pw.flush();
        } catch (Exception e) {
            log.error(e.getMessage(), e);
        }
    }

    @ExceptionHandler({ DataAccessException.class, SQLException.class })
    public ResponseEntity<Map<String, Object>> databaseExceptionHandler(
            Exception exception, HttpServletRequest request) {
        return databaseErrorResponse(exception, request);
    }

    @ExceptionHandler({ CoreException.class })
    public void frameworkExceptionHandler(HttpServletRequest request, HttpServletResponse response, Exception exception,
            InputStream is) {
        if (isDatabaseException(exception)) {
            writeDatabaseErrorResponse(response, exception, request);
            return;
        }
        log.error(exception.getMessage(), exception);
//        int stateCode = HttpStatus.INTERNAL_SERVER_ERROR.value();
        int stateCode = HttpStatus.OK.value();
        response.setCharacterEncoding(StandardCharsets.UTF_8.toString());
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setStatus(stateCode);
        // Unified handling method for AJAX requests
        R<?> r = new R<>(exception);
        try (PrintWriter pw = response.getWriter();) {
            pw.write(JSON.toJSONString(r));
            pw.flush();
        } catch (Exception e) {
            log.error(e.getMessage(), e);
        }
    }

    @ExceptionHandler(Denied.class)
    public ResponseEntity<Map<String, Object>> managementDenied(Denied exception) {
        var body = new LinkedHashMap<String, Object>();
        body.put("code", exception.code());
        String message = exception.getReason();
        if (message != null && !message.isBlank()) {
            body.put("message", message);
        }
        String correlationId = ServiceLogContext.capture().get("correlationId");
        if (correlationId != null && !correlationId.isBlank()) {
            body.put("correlationId", correlationId);
        }
        return ResponseEntity.status(exception.getStatusCode()).body(body);
    }

    @ExceptionHandler(IdentityPluginException.class)
    public ResponseEntity<Map<String, Object>> identityPluginFailure(IdentityPluginException exception) {
        var body = new LinkedHashMap<String, Object>();
        body.put("success", false);
        body.put("code", exception.errorCode());
        String message = exception.getReason();
        if (message != null && !message.isBlank()) {
            body.put("message", message);
        }
        String correlationId = ServiceLogContext.capture().get("correlationId");
        if (correlationId != null && !correlationId.isBlank()) {
            body.put("correlationId", correlationId);
        }
        return ResponseEntity.status(exception.getStatusCode()).body(body);
    }

    @ExceptionHandler(OwnerRefusal.class)
    public ResponseEntity<JSONObject> ownerRefusal(OwnerRefusal refusal) {
        JSONObject body = new JSONObject();
        refusal.writeTo(body);
        String correlationId = ServiceLogContext.capture().get("correlationId");
        if (correlationId != null && !correlationId.isBlank()) {
            body.put("correlationId", correlationId);
        }
        return ResponseEntity.ok(body);
    }

    // /** Unified exception wrapping **/
    @ExceptionHandler({})
    public void exceptionHandler(HttpServletRequest request, HttpServletResponse response, Exception exception) {
        if (isDatabaseException(exception)) {
            writeDatabaseErrorResponse(response, exception, request);
            return;
        }
        // Unified logging
        log.error(exception.getMessage(), exception);
//        int stateCode = HttpStatus.INTERNAL_SERVER_ERROR.value();
        int stateCode = HttpStatus.OK.value();
        int realCode = stateCode;
        String message = exception.getMessage();
        if (exception instanceof ResponseStatusException refusal) {
            realCode = refusal.getStatusCode().value();
            stateCode = realCode;
            message = refusal.getReason();
        }
        if (exception instanceof HttpMessageNotReadableException) {
            message = "Invalid parameters!";
        }

        // Exception handling
        response.setCharacterEncoding(StandardCharsets.UTF_8.toString());
        response.setContentType(MediaType.APPLICATION_JSON_VALUE);
        response.setStatus(stateCode);
        // Unified handling method for AJAX requests
        R<String> r = new R<>(false, realCode, message);
        try (PrintWriter pw = response.getWriter();) {
            pw.write(JSON.toJSONString(r));
            pw.flush();
        } catch (Exception e) {
            log.error(e.getMessage(), e);
        }
    }

    @Override
    public boolean supports(@NonNull MethodParameter returnType,
            @NonNull Class<? extends HttpMessageConverter<?>> converterType) {
        // Need to test whether file types go through this method; if they do, it should return false
        return true;
    }

    @Override
    public Object beforeBodyWrite(@Nullable Object body, @NonNull MethodParameter returnType,
            @NonNull MediaType selectedContentType,
            @NonNull Class<? extends HttpMessageConverter<?>> selectedConverterType, @NonNull ServerHttpRequest request,
            @NonNull ServerHttpResponse response) {
        if (body == null) {
            return body;
        }
        if (body instanceof R) {
            R<?> t = (R<?>) body;
            if (t.getCode() != 200) {
                HttpStatus resolve = HttpStatus.resolve(t.getCode());
                if (resolve != null) {
                    response.setStatusCode(resolve);
                }
            }
            return body;
        }
//        else if (body instanceof String) {
//            return JSON.toJSONString(new R<>(body));
//        }
//        if (body instanceof JSONObject) {
//        return body;
//        }
//        return new R<>(body);
        return body;
    }

}
