package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.authorization.ObjectCoauthorService;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import jakarta.servlet.http.HttpServletRequest;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
public final class ObjectCoauthorController {
    public static final String PATH = "/platform/object-coauthors";

    private final SaTokenIdentityService identity;
    private final AuthorizationService authorization;
    private final ObjectCoauthorService coauthors;

    public ObjectCoauthorController(
            SaTokenIdentityService identity,
            AuthorizationService authorization,
            ObjectCoauthorService coauthors) {
        this.identity = identity;
        this.authorization = authorization;
        this.coauthors = coauthors;
    }

    @ManagementEndpoint(value = {
            ObjectSave.APPLICATION, ObjectSave.PANEL, ObjectSave.PROJECTION, ObjectSave.COMPONENT,
            ObjectSave.AGENT, ObjectSave.METRIC, ObjectSave.READ_FUNCTION, ObjectSave.WRITE_FUNCTION,
            ObjectSave.ACTION, ObjectSave.WORKFLOW, ObjectSave.TRIGGER
    }, enforced = false)
    @PostMapping(PATH)
    public ObjectCoauthorService.UpdateResult update(
            HttpServletRequest request,
            @RequestBody ObjectCoauthorService.UpdateInput input) {
        if (request.getAttribute(QueryGrantService.ATTRIBUTE) != null) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Normal user authentication is required.");
        }
        var user = identity.getCurrentUser();
        if (user == null || !user.isEnable() || user.getId() == null || user.getId().isBlank()
                || user.getDomainId() == null || user.getDomainId().isBlank()) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "An active user in a domain is required.");
        }
        var actor = new VerifiedIdentity(user.getDomainId(), identity.workbenchSubjectId(user), QueryGrantService.limit(request));
        var subject = authorization.resolveSubject(actor).withJavaUserId(user.getId());
        var copy = GovernancePanelCopy.of(request.getHeader(ControllerConst.LANG_HEADER_KEY));
        return coauthors.update(subject, input, copy);
    }
}
