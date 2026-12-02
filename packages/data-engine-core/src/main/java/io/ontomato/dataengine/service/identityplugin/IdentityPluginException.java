package io.ontomato.dataengine.service.identityplugin;

import org.springframework.web.server.ResponseStatusException;

/** Platform error at an identity plugin boundary. */
public final class IdentityPluginException extends ResponseStatusException {
    private final String errorCode;

    public IdentityPluginException(int status, String errorCode, String message) {
        super(org.springframework.http.HttpStatusCode.valueOf(status), message, null);
        this.errorCode = errorCode;
    }

    public String errorCode() { return errorCode; }
}
