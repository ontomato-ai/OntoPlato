package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import io.ontomato.dataengine.service.PraxisServiceAuthentication;
import io.ontomato.dataengine.service.impl.DomainSvcImpl;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
public class InternalDomainController {
    public static final String IDS_PATH = "/internal/domains/ids";

    private final DomainSvcImpl domains;
    private final WorkbenchServiceAuthentication workbenchAuthentication;
    private final PraxisServiceAuthentication praxisAuthentication;

    public InternalDomainController(
            DomainSvcImpl domains,
            WorkbenchServiceAuthentication workbenchAuthentication,
            PraxisServiceAuthentication praxisAuthentication) {
        this.domains = domains;
        this.workbenchAuthentication = workbenchAuthentication;
        this.praxisAuthentication = praxisAuthentication;
    }

    @GetMapping(IDS_PATH)
    public List<String> ids(HttpServletRequest request) {
        if (!workbenchAuthentication.authenticated(request)
                && !praxisAuthentication.authenticated(request)) {
            throw new ResponseStatusException(
                    HttpStatus.FORBIDDEN, "Workbench or Praxis service authorization is required");
        }
        return domains.listDomainIds();
    }
}
