package io.ontomato.dataengine.util;

import io.ontomato.dataengine.service.sys.bean.UserDetail;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

/** The verified API key identity and its authorization lifetime for this request. */
public record ApiKeyRequest(UserDetail user, Long expiresAt) {
    private static final String ATTRIBUTE = ApiKeyRequest.class.getName();

    public static void bind(HttpServletRequest request, UserDetail user, int timeoutSeconds) {
        Long expiresAt = timeoutSeconds == -1 ? null : System.currentTimeMillis() + timeoutSeconds * 1000L;
        request.setAttribute(ATTRIBUTE, new ApiKeyRequest(user, expiresAt));
    }

    public static ApiKeyRequest from(HttpServletRequest request) {
        return request == null ? null : (ApiKeyRequest) request.getAttribute(ATTRIBUTE);
    }

    public static ApiKeyRequest current() {
        var attributes = RequestContextHolder.getRequestAttributes();
        return attributes instanceof ServletRequestAttributes servlet
                ? from(servlet.getRequest())
                : null;
    }
}
