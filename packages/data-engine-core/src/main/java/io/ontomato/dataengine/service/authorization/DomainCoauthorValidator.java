package io.ontomato.dataengine.service.authorization;

import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

/**
 * Single owner rule for normalizing and validating coauthor member IDs within a domain.
 *
 * <p>Existing coauthor IDs already persisted on an object are allowed to stay unchanged even if a member
 * was later disabled, while every newly added coauthor must be an active, enabled member of the domain.
 * The immutable creator is never duplicated into the coauthor list.</p>
 */
@Component
public class DomainCoauthorValidator {
    private final MemberPrincipalDirectory principals;

    public DomainCoauthorValidator(MemberPrincipalDirectory principals) {
        this.principals = principals;
    }

    public List<String> normalizeAndValidate(
            String domainId,
            String ownerId,
            Collection<String> existingCoauthorIds,
            Collection<String> requestedCoauthorIds) {
        var normalized = normalize(ownerId, requestedCoauthorIds);
        Set<String> existing = existingCoauthorIds == null ? Set.of() : Set.copyOf(existingCoauthorIds);
        var added = new ArrayList<String>();
        for (String id : normalized) {
            if (!existing.contains(id)) added.add(id);
        }
        requireActiveMembers(domainId, added);
        return List.copyOf(normalized);
    }

    public List<String> normalizeDraft(String domainId, String ownerId, Collection<String> requestedCoauthorIds) {
        var members = normalize(ownerId, requestedCoauthorIds);
        var ids = new LinkedHashSet<>(members);
        ids.add(ownerId);
        var names = principals.principalNames(domainId, ids);
        for (String id : ids) {
            if (!names.containsKey(id)) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Draft author must be a member of this domain: " + id);
            }
        }
        return List.copyOf(members);
    }

    private static Set<String> normalize(String ownerId, Collection<String> requestedCoauthorIds) {
        if (requestedCoauthorIds == null) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "coauthorIds must be a member ID array.");
        }
        var normalized = new LinkedHashSet<String>();
        for (String raw : requestedCoauthorIds) {
            if (raw == null || raw.isBlank()) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid coauthor member ID.");
            }
            String id = raw.trim();
            if (id.equals(ownerId)) continue;
            normalized.add(id);
        }
        return normalized;
    }

    public void requireActiveMembers(String domainId, Collection<String> memberIds) {
        if (memberIds == null || memberIds.isEmpty()) return;
        var ids = memberIds.stream().distinct().toList();
        var active = principals.activePrincipalIds(domainId, ids);
        for (String id : ids) {
            if (!active.contains(id)) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST,
                        "Coauthor must be an active member of this domain: " + id);
            }
        }
    }
}
