package io.ontomato.dataengine.applications;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.applications.ApplicationPanelUse;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.sys.ApplicationRegistry;
import io.ontomato.dataengine.service.sys.UserSvc;
import io.ontomato.dataengine.service.authorization.ApplicationEntryPolicies;
import io.ontomato.dataengine.service.authorization.JdbcAuthorizationStore;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryContentCandidates;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryOpeningResult;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import java.util.Map;
import io.ontomato.dataengine.util.ApiKeyUtil;
import io.ontomato.dataengine.util.SaTokenSession;
import java.util.List;
import java.util.Set;
import org.springframework.context.annotation.DependsOn;
import org.springframework.stereotype.Component;

@Component
@DependsOn("applicationIdentityUpgrade")
public class ApplicationAccess {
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
            List<EntryContentCandidates> candidates, Map<String, String> changeSequences) {
        return policies.grantInitialEntries(publisher, targetKeys, candidates, changeSequences);
    }

    public void requestDomainEntryOpening(User user, String targetKey, boolean open) {
        entryPolicies.requestDomainEntryOpening(user, targetKey, open);
    }

    public void retireEntries(String domainId, Set<String> targetKeys) {
        entryPolicies.retireEntries(domainId, targetKeys);
    }

    public Set<String> domainOpenEntryIds(String domainId) {
        if (domainId == null || domainId.isBlank()) return Set.of();
        var policy = authorizationStore.domainPolicy(domainId);
        if (policy == null) return Set.of();
        return authorizationStore.objectKeysByVerb(domainId, Kind.ENTRY, Set.of(Verb.ENTER), Set.of(policy.policyId()))
                .getOrDefault(Verb.ENTER, Set.of());
    }
}
