package io.ontomato.dataengine.service.authorization;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;
import static org.junit.jupiter.api.Assertions.assertEquals;

import io.ontomato.dataengine.service.authorization.OwnershipAdmission.Result;
import org.junit.jupiter.api.Test;

class OwnershipAdmissionTest {
    private static final OwnerFacts DRAFT_BY_AUTHOR = new OwnerFacts("author", DefinitionState.DRAFT);

    @Test void anActionAuthorReadsTheirOwnDraftWithoutAnObjectGrantButCannotRunIt() {
        assertEquals(Result.ALLOWED, OwnershipAdmission.decide("author", Kind.ACTION, Verb.VIEW, DRAFT_BY_AUTHOR, false));
        assertEquals(Result.ALLOWED, OwnershipAdmission.decide("author", Kind.ACTION, Verb.EDIT, DRAFT_BY_AUTHOR, false));
        assertEquals(Result.PASS_TO_POLICY, OwnershipAdmission.decide("author", Kind.ACTION, Verb.USE, DRAFT_BY_AUTHOR, false));
        assertEquals(Result.PASS_TO_POLICY, OwnershipAdmission.decide("author", Kind.ACTION, Verb.EXECUTE, DRAFT_BY_AUTHOR, false));
        assertEquals(Result.PRIVATE_DRAFT, OwnershipAdmission.decide("someone-else", Kind.ACTION, Verb.VIEW, DRAFT_BY_AUTHOR, false));
    }
}
