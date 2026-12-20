package io.ontomato.dataengine.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import org.springframework.context.annotation.Bean;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
public class PrincipalDirectoryController {
    public static final String PATH = "/platform/identity/principals";

    private final SaTokenIdentityService identity;
    private final MemberPrincipalDirectory directory;

    public PrincipalDirectoryController(SaTokenIdentityService identity, MemberPrincipalDirectory directory) {
        this.identity = identity;
        this.directory = directory;
    }

    public record DirectoryRead(String kind, List<String> ids, String keyword, Integer limit, Boolean activeOnly) {
        public DirectoryRead(String kind, List<String> ids, String keyword, Integer limit) {
            this(kind, ids, keyword, limit, null);
        }
    }
    public record DirectoryEntry(String id, String name, String kind) {}
    public record DirectoryResult(List<DirectoryEntry> options) {}
    private record MemberOption(String primaryKey, String value, String label) {}
    private record MemberOptionList(List<MemberOption> options) {}

    @Owned
    @PostMapping(PATH)
    public DirectoryResult read(@RequestBody DirectoryRead request) {
        var user = identity.getCurrentUser();
        if (user == null || user.getDomainId() == null || user.getDomainId().isBlank()) {
            throw new ResponseStatusException(HttpStatus.UNAUTHORIZED, "Authentication required");
        }

        return read(user.getDomainId(), request);
    }

    @Bean
    WorkbenchPanelRead principalDirectoryPanelRead(ObjectMapper json) {
        return new WorkbenchPanelRead("platform:User", "principalDirectory", (subject, parameters) ->
                read(subject.identity().domainId(), json.convertValue(parameters, DirectoryRead.class)));
    }

    @Bean
    WorkbenchPanelRead domainMemberOptionsPanelRead() {
        return new WorkbenchPanelRead("platform:User", "memberOptions", (subject, parameters) -> {
            String keyword = parameters.getOrDefault("keyword", "") instanceof String text ? text.strip() : "";
            var candidates = directory.searchPrincipals(subject.identity().domainId(), keyword, 100);
            var options = candidates.stream()
                    .map(option -> new MemberOption(option.id(), option.id(), option.name()))
                    .toList();
            return new MemberOptionList(options);
        });
    }

    @Bean
    WorkbenchPanelRead domainMemberResolvePanelRead(LangService lang) {
        return new WorkbenchPanelRead("platform:User", "memberResolve", (subject, parameters) -> {
            if (!(parameters.get("values") instanceof List<?> values))
                throw new OwnerRefusal("PANEL_READ_INPUT_INVALID", "Expected a list of member IDs");
            var ids = new ArrayList<String>(values.size());
            for (var value : values) {
                if (!(value instanceof String id) || id.isBlank())
                    throw new OwnerRefusal("PANEL_READ_INPUT_INVALID", "Expected nonempty member IDs");
                ids.add(id);
            }
            var names = directory.principalNames(subject.identity().domainId(), ids);
            return Map.of("options", ids.stream().map(id -> {
                var name = names.get(id);
                if (name != null) return Map.of("primaryKey", id, "value", id, "label", name);
                var locale = LocaleContextHolder.getLocale().toLanguageTag();
                return Map.of("primaryKey", id, "value", id, "label", id, "unavailable",
                        Map.of("reason", lang.get(locale, "platformSchedules.form.memberUnavailable")));
            }).toList());
        });
    }

    private DirectoryResult read(String domainId, DirectoryRead request) {
        String kind = request.kind();
        boolean members = "member".equals(kind);
        if (!members && !"role".equals(kind)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected member or role kind");
        }
        if (request.ids() != null) {
            if (!members || request.keyword() != null || request.limit() != null
                    || request.ids().stream().anyMatch(id -> id == null || id.isBlank())) {
                throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected member IDs for name resolution");
            }
            var ids = request.ids().stream().distinct().toList();
            var names = Boolean.TRUE.equals(request.activeOnly())
                    ? directory.activePrincipalNames(domainId, ids)
                    : directory.principalNames(domainId, ids);
            return new DirectoryResult(ids.stream()
                    .filter(names::containsKey)
                    .map(id -> new DirectoryEntry(id, names.get(id), kind))
                    .toList());
        }

        if (request.limit() == null) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected a search limit");
        }
        int limit = Math.max(1, Math.min(request.limit(), 100));
        String keyword = request.keyword() == null ? "" : request.keyword().strip();
        var candidates = members ? directory.searchPrincipals(domainId, keyword, limit)
                : directory.searchRoles(domainId, keyword, limit);
        return new DirectoryResult(candidates.stream()
                .map(option -> new DirectoryEntry(option.id(), option.name(), kind))
                .toList());
    }
}
