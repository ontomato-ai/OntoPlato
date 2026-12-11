package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import io.ontomato.dataengine.applications.ApplicationPanelReferences.InitialEntryRoot;
import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.productstorage.GovernedEntryDependencies;
import io.ontomato.dataengine.service.PlatformEvents;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import jakarta.servlet.http.HttpServletRequest;
import java.util.Map;
import java.util.List;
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
    public static final String DEPENDENCIES = "/platform/applications/service/entry-dependencies";
    public static final String EVENTS = "/platform/events/service";

    public record ReadDependencies(String domainId, Set<String> entryKeys, List<InitialEntryRoot> candidates) {}

    private final GovernedEntryDependencies dependencies;
    private final PlatformEvents events;
    private final WorkbenchServiceAuthentication authentication;

    public EntryDependencyController(GovernedEntryDependencies dependencies, PlatformEvents events,
            WorkbenchServiceAuthentication authentication) {
        this.dependencies = dependencies;
        this.events = events;
        this.authentication = authentication;
    }

    @PostMapping(DEPENDENCIES)
    public R<?> dependencies(HttpServletRequest request, @RequestBody ReadDependencies input) {
        authentication.authenticate(request);
        if (input.domainId() == null || input.domainId().isBlank()
                || (input.entryKeys() == null) == (input.candidates() == null))
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Supply a domain and either entry keys or candidate roots");
        var entries = input.candidates() == null
                ? dependencies.readRegistered(input.domainId(), input.entryKeys())
                : dependencies.readCandidates(input.domainId(), input.candidates());
        return R.ok(Map.of("entries", entries));
    }

    @GetMapping(EVENTS)
    public R<PlatformEvents.Page> events(HttpServletRequest request,
            @RequestParam(defaultValue = "0") long after, @RequestParam(defaultValue = "100") int limit) {
        authentication.authenticate(request);
        return R.of(events.read(after, limit));
    }
}
