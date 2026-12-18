package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.bean.workflow.GrantScope;
import java.util.Set;
import java.util.List;
import java.util.Collection;

public final class AuthorizationWildcards {
    public static final String ALL = "*";

    private AuthorizationWildcards() {}

    public static boolean isGlobalWildcard(String key) {
        return ALL.equals(key);
    }

    public static boolean isAppEntryWildcard(Kind kind, String key) {
        return kind == Kind.ENTRY && appIdOfEntryWildcard(key) != null;
    }

    public static boolean isWildcardKey(Kind kind, String key) {
        return isGlobalWildcard(key) || isAppEntryWildcard(kind, key);
    }

    public static String appIdOfEntryWildcard(String key) {
        int slash = key.indexOf('/');
        return slash > 0 && slash == key.length() - 2 && key.endsWith("/*") && key.indexOf('*') == slash + 1
                && !"object-detail".equals(key.substring(0, slash))
                ? key.substring(0, slash) : null;
    }

    public static String appEntryWildcard(String appId) {
        return appId + "/" + ALL;
    }

    public static boolean includesManagement(Set<String> selection, String operationId) {
        return selection.contains(operationId) || selection.contains(ALL);
    }

    static boolean isObjectDetailEntry(ObjectTarget target) {
        return target.kind() == Kind.ENTRY && target.id().startsWith(
                io.ontomato.dataengine.productstorage.GovernedEntryDependencies.OBJECT_DETAIL_PREFIX);
    }

    public static Set<String> matchingKeys(ObjectTarget target) {
        if (isWildcardKey(target.kind(), target.id()) || isObjectDetailEntry(target)) return Set.of(target.id());
        int slash = target.id().indexOf('/');
        return target.kind() == Kind.ENTRY && slash > 0 && slash < target.id().length() - 1
                ? Set.of(target.id(), ALL, appEntryWildcard(target.id().substring(0, slash)))
                : Set.of(target.id(), ALL);
    }

    public static boolean matches(ObjectTarget target, ObjectGrant grant) {
        var source = grant.target();
        return source.domainId().equals(target.domainId()) && source.kind() == target.kind()
                && matchingKeys(target).contains(source.id())
                && validScope(source, grant.verb(), grant.scope());
    }

    static boolean covers(ObjectGrant wildcard, ObjectGrant exact) {
        return wildcard.policyId().equals(exact.policyId())
                && isWildcardKey(wildcard.target().kind(), wildcard.target().id())
                && !isWildcardKey(exact.target().kind(), exact.target().id())
                && ObjectPermissionVocabulary.satisfyingStoredVerbs(exact.target().kind(), exact.verb())
                        .contains(wildcard.verb())
                && matches(exact.target(), wildcard);
    }

    public record GrantSummary(Kind kind, String targetKey, Verb verb) {}

    public static List<GrantSummary> summarize(Collection<ObjectGrant> grants) {
        return grants.stream().filter(grant -> isWildcardKey(grant.target().kind(), grant.target().id())
                        && validScope(grant.target(), grant.verb(), grant.scope()))
                .map(grant -> new GrantSummary(grant.target().kind(), grant.target().id(), grant.verb()))
                .distinct().toList();
    }

    static boolean validScope(ObjectTarget target, Verb verb, GrantScope scope) {
        return verb != Verb.EXECUTE || !isGlobalWildcard(target.id()) || GrantScope.ALL.equals(scope);
    }
}
