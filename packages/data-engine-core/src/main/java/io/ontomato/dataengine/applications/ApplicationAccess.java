package io.ontomato.dataengine.applications;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationWildcards;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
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
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import org.springframework.context.annotation.DependsOn;
import org.springframework.stereotype.Component;

@Component
@DependsOn("applicationIdentityUpgrade")
public class ApplicationAccess {
    public record EntryAdmission(String state, String label, boolean domainWide, List<String> policyNames) {}

    private final UserSvc users;
    private final ApplicationRegistry registry;
    private final JdbcAuthorizationStore authorizationStore;
    private final AuthorizationPolicies policies;
    private final MarketInstallationStore marketInstallations;

    public ApplicationAccess(UserSvc users, ApplicationRegistry registry,
            JdbcAuthorizationStore authorizationStore, AuthorizationPolicies policies, MarketInstallationStore marketInstallations) {
        this.users = users;
        this.registry = registry;
        this.authorizationStore = authorizationStore;
        this.policies = policies;
        this.marketInstallations = marketInstallations;
    }

    public User entryUser(String credential) {
        if (credential == null || credential.isBlank()) return null;
        var user = SaTokenSession.getUserByToken(credential);
        if (user != null) return user;
        var keyed = users.getUserByApiKeyHash(ApiKeyUtil.hashApiKey(credential));
        return keyed != null && keyed.isEnable() ? keyed : null;
    }

    public ApplicationCatalog.Declaration extendBuiltinDeclaration(String applicationId,
            ApplicationCatalog.Declaration declaration) {
        return registry.extendBuiltinDeclaration(applicationId, declaration);
    }

    Set<String> managedApplicationIds(String domainId) {
        return marketInstallations.list(domainId).stream().flatMap(item -> item.facts().products().stream())
                .filter(product -> Kind.APPLICATION.name().equals(product.kind()) && "installed".equals(product.ownership()))
                .map(MarketInstallationStore.Product::id).collect(java.util.stream.Collectors.toUnmodifiableSet());
    }

    boolean isManagedApplication(String domainId, String applicationId) {
        return domainId != null && marketInstallations.isManagedProduct(domainId, Kind.APPLICATION.name(), applicationId);
    }

    String managedApplicationReason(Locale locale) {
        return MarketInstallationStore.managedMessage(locale);
    }

    void requireProductWrite(JSONObject app, UUID installationId) {
        var target = ApplicationCatalog.applicationTarget(app);
        marketInstallations.requireProductWrite(target.domainId(), target.kind().name(), target.id(), installationId);
    }

    public void retire(JSONObject app) {
        var target = ApplicationCatalog.applicationTarget(app);
        authorizationStore.retireObject(target);
    }

    public EntryOpeningResult initialOpenEntries(SubjectContext publisher, Set<String> targetKeys,
            List<EntryContentCandidates> candidates) {
        return policies.grantInitialEntries(publisher, targetKeys, candidates);
    }

    public void retireApplicationEntries(String domainId, String appId) {
        authorizationStore.retireApplicationEntries(domainId, appId);
    }

    public void retireEntries(String domainId, Set<String> targetKeys) {
        authorizationStore.retireEntries(domainId, targetKeys);
    }

    public void retireBuiltin(String applicationId) {
        authorizationStore.retireObjectAllDomains(Kind.APPLICATION, applicationId);
        authorizationStore.retireApplicationEntriesAllDomains(applicationId);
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
        var grants = authorizationStore.effectiveApplicationEntryGrants(domainId, applicationId);
        var policyNamesById = authorizationStore.domainObjectPolicyNames(domainId);
        var result = new LinkedHashMap<String, EntryAdmission>();
        for (var use : uses) {
            String targetKey = ApplicationEntryEvents.entryId(applicationId, use.id());
            var target = new ObjectTarget(domainId, Kind.ENTRY, targetKey);
            var grantedPolicies = grants.stream()
                    .filter(grant -> grant.verb() == Verb.ENTER && AuthorizationWildcards.matches(target, grant))
                    .map(grant -> grant.policyId()).collect(java.util.stream.Collectors.toCollection(LinkedHashSet::new));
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
