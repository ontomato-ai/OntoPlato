package io.ontomato.dataengine.service.identityplugin;

import org.springframework.web.server.ResponseStatusException;

/** Platform error at an identity plugin boundary. */
public final class IdentityPluginException extends ResponseStatusException {
    private final String errorCode;
    private final String operatorReason;

    public IdentityPluginException(int status, String errorCode, String message) {
        this(status, errorCode, message, message);
    }

    public IdentityPluginException(int status, String errorCode, String publicMessage, String operatorReason) {
        super(org.springframework.http.HttpStatusCode.valueOf(status), publicMessage, null);
        this.errorCode = errorCode;
        this.operatorReason = operatorReason != null ? operatorReason : publicMessage;
    }

    public String errorCode() { return errorCode; }

    /** Detailed failure message for super-admin responses, sync run records, and server logs. */
    public String operatorReason() { return operatorReason; }
}
