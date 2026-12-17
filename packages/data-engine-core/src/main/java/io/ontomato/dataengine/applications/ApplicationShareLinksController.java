package io.ontomato.dataengine.applications;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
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

    @PostMapping(PATH)
    public ResponseEntity<ApplicationShareLinks.Created> create(HttpServletRequest request, @RequestBody ApplicationShareLinks.Create input) {
        return ResponseEntity.status(HttpStatus.CREATED).cacheControl(CacheControl.noStore()).body(shares.create(request, input));
    }

    @GetMapping(PATH)
    public List<ApplicationShareLinkRepository.Link> list(HttpServletRequest request,
            @RequestParam(defaultValue = "false") boolean domain, @RequestParam(defaultValue = "1") int page,
            @RequestParam(defaultValue = "50") int size) {
        return shares.list(request, domain, page, size);
    }

    @DeleteMapping(PATH + "/{id}")
    @ResponseStatus(HttpStatus.NO_CONTENT)
    public void revoke(HttpServletRequest request, @PathVariable String id) {
        shares.revoke(request, id);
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
