package io.ontomato.dataengine.applications;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryContentCandidates;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryOpeningResult;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SaTokenSession;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.springframework.context.annotation.DependsOn;
import org.springframework.stereotype.Component;

@Component
@DependsOn("applicationIdentityUpgrade")
public class ApplicationAccess {
    public record EntryAdmission(String state, String label, boolean domainWide, List<String> policyNames) {}

    private final UserSvc users;
    private final ApplicationRegistry registry;
    private final ApplicationEntryPolicies entryPolicies;
    private final JdbcAuthorizationStore authorizationStore;
    private final AuthorizationPolicies policies;

    public ApplicationAccess(UserSvc users, ApplicationRegistry registry,
            ApplicationEntryPolicies entryPolicies, JdbcAuthorizationStore authorizationStore, AuthorizationPolicies policies) {
        this.users = users;
        this.registry = registry;
        this.entryPolicies = entryPolicies;
        this.authorizationStore = authorizationStore;
        this.policies = policies;
    }

    public User entryUser(String credential) {
        if (credential == null || credential.isBlank()) return null;
        var user = SaTokenSession.getUserByToken(credential);
        if (user != null) return user;
        var keyed = users.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(credential));
        return keyed != null && keyed.isEnable() ? keyed : null;
    }

    public List<ApplicationPanelUse> builtinEntries(String applicationId) {
        return registry.builtinEntries(applicationId);
    }

    public void declare(JSONObject app, ApplicationCatalog.Declaration declaration, boolean created) {
        var domainId = app.getString("domainId");
        var applicationId = app.getString("id");
        if (domainId == null) {
            registry.applyBuiltinPresentation(applicationId);
        }
    }

    public void retire(JSONObject app) {
        var target = ApplicationCatalog.applicationTarget(app);
        authorizationStore.retireObject(target);
    }

    public EntryOpeningResult initialOpenEntries(SubjectContext publisher, Set<String> targetKeys,
            List<EntryContentCandidates> candidates) {
        return policies.grantInitialEntries(publisher, targetKeys, candidates);
    }

    public void retireEntries(String domainId, Set<String> targetKeys) {
        entryPolicies.retireEntries(domainId, targetKeys);
    }

    public boolean canReadPolicies(SubjectContext subject) {
        return policies != null && policies.canReadPolicies(subject);
    }

    public String domainPolicyId(String domainId) {
        if (domainId == null || domainId.isBlank()) return null;
        var policy = authorizationStore.domainPolicy(domainId);
        return policy == null ? null : policy.policyId();
    }

    public Set<String> domainOpenEntryIds(String domainId) {
        if (domainId == null || domainId.isBlank()) return Set.of();
        var policy = authorizationStore.domainPolicy(domainId);
        if (policy == null) return Set.of();
        return authorizationStore.objectKeysByVerb(domainId, Kind.ENTRY, Set.of(Verb.ENTER), Set.of(policy.policyId()))
                .getOrDefault(Verb.ENTER, Set.of());
    }

    public Map<String, EntryAdmission> entryAdmissions(
            String domainId, String applicationId, List<ApplicationPanelUse> uses, GovernancePanelCopy copy) {
        if (domainId == null || domainId.isBlank() || uses.isEmpty()) return Map.of();
        var domainPolicy = authorizationStore.domainPolicy(domainId);
        String domainPolicyId = domainPolicy == null ? null : domainPolicy.policyId();
        var grants = authorizationStore.applicationEntryGrants(domainId, applicationId);
        var policyNamesById = authorizationStore.domainObjectPolicyNames(domainId);
        var policiesByEntry = new LinkedHashMap<String, Set<String>>();
        for (var grant : grants) {
            if (grant.verb() != Verb.ENTER) continue;
            policiesByEntry.computeIfAbsent(grant.target().id(), ignored -> new LinkedHashSet<>()).add(grant.policyId());
        }
        var useById = new LinkedHashMap<String, ApplicationPanelUse>(uses.size());
        for (var use : uses) {
            useById.put(use.id(), use);
        }
        var result = new LinkedHashMap<String, EntryAdmission>();
        for (var use : uses) {
            if (use.isDetailEntry()) {
                var owner = useById.get(use.detailOf());
                String ownerName = owner == null ? use.detailOf() : owner.displayName(copy.locale());
                if (ownerName == null || ownerName.isBlank()) ownerName = use.detailOf();
                result.put(use.id(), new EntryAdmission("follows",
                        copy.format("application.entryAccess.follows", Map.of("list", ownerName)),
                        false, List.of()));
                continue;
            }
            String targetKey = ApplicationEntryEvents.entryId(applicationId, use.id());
            var grantedPolicies = policiesByEntry.getOrDefault(targetKey, Set.of());
            boolean domainWide = domainPolicyId != null && grantedPolicies.contains(domainPolicyId);
            var namedPolicies = new ArrayList<String>();
            for (String policyId : grantedPolicies) {
                if (policyId.equals(domainPolicyId)) continue;
                namedPolicies.add(policyNamesById.getOrDefault(policyId, policyId));
            }
            if (domainWide) {
                result.put(use.id(), new EntryAdmission("domain", copy.get("objectPerm.domainWide"), true, List.copyOf(namedPolicies)));
            } else if (!namedPolicies.isEmpty()) {
                result.put(use.id(), new EntryAdmission("policy",
                        copy.format("application.entryAccess.policies", Map.of("count", namedPolicies.size())),
                        false, List.copyOf(namedPolicies)));
            } else {
                result.put(use.id(), new EntryAdmission("none", copy.get("application.entryAccess.none"), false, List.of()));
            }
        }
        return Map.copyOf(result);
    }
}
