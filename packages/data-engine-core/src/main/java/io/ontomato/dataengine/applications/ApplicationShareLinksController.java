package io.ontomato.dataengine.applications;

import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import jakarta.servlet.http.HttpServletRequest;
import lombok.RequiredArgsConstructor;
import org.springframework.http.CacheControl;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.*;

@RestController
@Owned
@RequiredArgsConstructor
public class ApplicationShareLinksController {
    private static final String PATH = "/platform/share-links";
    private final ApplicationShareLinks shares;
    private final WorkbenchServiceAuthentication workbench;

    public record Revoke(String id) {}

    @PostMapping(PATH)
    public ResponseEntity<ApplicationShareLinks.Created> create(HttpServletRequest request, @RequestBody ApplicationShareLinks.Create input) {
        return ResponseEntity.status(HttpStatus.CREATED).cacheControl(CacheControl.noStore()).body(shares.create(request, input));
    }

    @PostMapping("/internal/panel/application-share-links/revoke")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void revokeFromPanel(HttpServletRequest request, @RequestBody Revoke input) {
        workbench.authenticate(request);
        if (input.id() == null || input.id().isBlank()) throw ApplicationCatalog.bad("A share link ID is required");
        shares.revoke(request, input.id());
    }

    @GetMapping(PATH + "/options")
    public ApplicationShareLinks.Options options(HttpServletRequest request, @RequestParam String applicationId,
            @RequestParam String address, @RequestParam(defaultValue = "") String keyword,
            @RequestParam(defaultValue = "1") int page, @RequestParam(defaultValue = "50") int size) {
        return shares.options(request, applicationId, address, keyword, page, size);
    }

    @PostMapping("/internal/share-links/access")
    public ApplicationShareLinks.ExternalAccess access(HttpServletRequest request) {
        return shares.admitExternalRequest(request);
    }
}
