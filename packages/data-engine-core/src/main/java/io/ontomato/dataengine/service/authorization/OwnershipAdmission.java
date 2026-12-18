package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

final class OwnershipAdmission {
    enum Result { ALLOWED, PRIVATE_DRAFT, PRIVATE_PERSONAL, PASS_TO_POLICY }

    private OwnershipAdmission() {}

    static Result decide(String userId, Kind kind, Verb verb, OwnerFacts owner, boolean approvedSandbox) {
        if (owner.personal()) return userId.equals(owner.ownerId()) && authorAllowed(kind, verb, approvedSandbox)
                ? Result.ALLOWED : Result.PRIVATE_PERSONAL;
        boolean author = userId.equals(owner.ownerId()) || owner.coauthorIds().contains(userId);
        if (owner.state() == DefinitionState.DRAFT && !author) return Result.PRIVATE_DRAFT;
        return author && authorAllowed(kind, verb, approvedSandbox) ? Result.ALLOWED : Result.PASS_TO_POLICY;
    }

    static boolean authorAllowed(Kind kind, Verb verb, boolean approvedSandbox) {
        // An action's author always reads and edits it; using or executing it waits for publication or an approved sandbox.
        if (kind == Kind.ACTION) return verb == Verb.VIEW || verb == Verb.EDIT || verb == Verb.EXECUTE && approvedSandbox;
        if (kind == Kind.ENTRY) return verb == Verb.ENTER;
        return verb == Verb.USE || verb == Verb.VIEW || verb == Verb.EDIT;
    }
}
