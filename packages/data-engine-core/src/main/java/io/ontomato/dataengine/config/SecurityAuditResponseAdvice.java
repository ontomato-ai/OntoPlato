package io.ontomato.dataengine.config;

import io.ontomato.dataengine.core.bean.R;
import java.util.Map;
import org.springframework.core.MethodParameter;
import org.springframework.http.MediaType;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.server.ServerHttpRequest;
import org.springframework.http.server.ServerHttpResponse;
import org.springframework.http.server.ServletServerHttpRequest;
import org.springframework.web.bind.annotation.ControllerAdvice;
import org.springframework.web.servlet.mvc.method.annotation.ResponseBodyAdvice;

/** Includes application-level refusals carried in otherwise successful HTTP responses. */
@ControllerAdvice
public class SecurityAuditResponseAdvice implements ResponseBodyAdvice<Object> {
    @Override
    public boolean supports(MethodParameter method, Class<? extends HttpMessageConverter<?>> converter) {
        return method.hasMethodAnnotation(io.ontomato.dataengine.service.authorization.ManagementEndpoint.class)
                || method.hasMethodAnnotation(org.springframework.web.bind.annotation.ExceptionHandler.class);
    }

    @Override
    public Object beforeBodyWrite(Object body, MethodParameter method, MediaType mediaType,
            Class<? extends HttpMessageConverter<?>> converter, ServerHttpRequest request, ServerHttpResponse response) {
        if (request instanceof ServletServerHttpRequest servlet) {
            boolean refused = body instanceof R<?> result && !result.isSuccess();
            if (body instanceof Map<?, ?> result) {
                Object kind = result.get("kind");
                refused = Boolean.FALSE.equals(result.get("success")) || "refusal".equals(kind)
                        || "failed".equals(kind) || "error".equals(kind);
            }
            if (refused) servlet.getServletRequest().setAttribute(ManagementEndpointConfig.AUDIT_FAILED, true);
        }
        return body;
    }
}
