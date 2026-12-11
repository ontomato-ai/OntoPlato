package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
public final class EntryDependencyController {
    public static final String AFFECTED_ROOTS = "/platform/applications/service/affected-entry-roots";
    public static final String DEPENDENCIES = "/platform/applications/service/entry-dependencies";
    public static final String EVENTS = "/platform/events/service";

    public record AffectedRoots(String domainId, Set<String> panelIds) {}
    public record ReadDependencies(String domainId, String entryKey) {}

    private final ApplicationCatalog catalog;
    private final GovernedEntryDependencies dependencies;
    private final PlatformEvents events;
    private final WorkbenchServiceAuthentication authentication;

    public EntryDependencyController(ApplicationCatalog catalog, GovernedEntryDependencies dependencies, PlatformEvents events,
            WorkbenchServiceAuthentication authentication) {
        this.catalog = catalog;
        this.dependencies = dependencies;
        this.events = events;
        this.authentication = authentication;
    }

    @PostMapping(DEPENDENCIES)
    public R<?> dependencies(HttpServletRequest request, @RequestBody ReadDependencies input) {
        authentication.authenticate(request);
        if (input.domainId() == null || input.domainId().isBlank() || input.entryKey() != null && input.entryKey().isBlank())
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A domain ID and, if supplied, an entry key are required");
        return R.of(Map.of("entries", dependencies.read(input.domainId(), input.entryKey())));
    }

    @PostMapping(AFFECTED_ROOTS)
    public R<?> roots(HttpServletRequest request, @RequestBody AffectedRoots input) {
        authentication.authenticate(request);
        if (input.panelIds() == null || input.domainId() != null && input.domainId().isBlank())
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "A panel set is required");
        return R.of(Map.of("entries", catalog.affectedEntryRoots(input.domainId(), input.panelIds())));
    }

    @GetMapping(EVENTS)
    public R<PlatformEvents.Page> events(HttpServletRequest request,
            @RequestParam(defaultValue = "0") long after, @RequestParam(defaultValue = "100") int limit) {
        authentication.authenticate(request);
        return R.of(events.read(after, limit));
    }
}
