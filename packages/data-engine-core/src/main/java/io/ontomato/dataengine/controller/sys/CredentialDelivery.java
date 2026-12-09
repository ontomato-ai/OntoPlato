package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.util.SaTokenSession;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

final class CredentialDelivery {
    static final String AGENT_EXECUTION_HEADER = "X-Ontomato-Agent-Execution";

    private CredentialDelivery() {}

    static void requireHuman(HttpServletRequest request) {
        // The callback replaces this marker on every outgoing request. Its presence only restricts delivery.
        if (request.getHeader(AGENT_EXECUTION_HEADER) != null) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,
                    "Generated credentials can only be delivered to the person performing the operation");
        }
    }

    /** A new credential goes only to the person signed in interactively: never to a Key, nor to an agent acting for them. */
    static void requireInteractiveLogin(HttpServletRequest request) {
        requireHuman(request);
        if (!SaTokenSession.isInteractiveLogin()) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,
                    "Credentials can only be created from an interactive login");
        }
    }
}
