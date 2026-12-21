package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import io.ontomato.dataengine.util.SaTokenSession;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

public final class CredentialDelivery {
    static final String AGENT_EXECUTION_HEADER = "X-Ontomato-Agent-Execution";

    private CredentialDelivery() {}

    static void requireHuman(HttpServletRequest request) {
        // The callback replaces this marker on every outgoing request. Its presence only restricts delivery.
        if (request.getHeader(AGENT_EXECUTION_HEADER) != null) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,
                    GovernanceRefusals.currentCopy().get("user.error.credentialHumanOnly"));
        }
    }

    /** A new credential goes only to the person signed in interactively: never to a Key, nor to an agent acting for them. */
    public static void requireInteractiveLogin(HttpServletRequest request) {
        requireHuman(request);
        if (!SaTokenSession.isInteractiveLogin()) {
            throw new ResponseStatusException(HttpStatus.FORBIDDEN,
                    GovernanceRefusals.currentCopy().get("user.error.credentialInteractiveRequired"));
        }
    }
}
