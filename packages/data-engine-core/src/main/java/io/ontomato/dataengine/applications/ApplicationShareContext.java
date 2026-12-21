package io.ontomato.dataengine.applications;

import static io.ontomato.dataengine.service.authorization.AuthorizationTypes.*;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import java.util.Set;
import org.springframework.http.HttpStatus;

public record ApplicationShareContext(String applicationId, User user, SubjectContext subject, Long expiresAt) {
    public String domainId() { return subject.identity().domainId(); }

    public void requireApplication(String target) {
        if (!applicationId.equals(target))
            throw new PlatformRefusalException(HttpStatus.FORBIDDEN, "SHARED_SOURCE_FORBIDDEN", "The entry is outside the shared application");
    }

    public record Limit(String domainId, String applicationId, Set<String> entryIds) implements CredentialLimit {
        private static final Set<Kind> PRODUCTS = Set.of(Kind.PANEL, Kind.PROJECTION, Kind.COMPONENT);

        @Override
        public boolean permits(Request request) {
            return switch (request) {
                case Entry entry -> domainId.equals(entry.target().domainId()) && entryIds.contains(entry.target().id());
                case PublishedObjectRead read -> PRODUCTS.contains(read.kind()) && read.verb() == Verb.USE;
                case ObjectAccess access -> domainId.equals(access.target().domainId())
                        && (PRODUCTS.contains(access.target().kind()) || access.target().kind() == Kind.METRIC)
                        && access.verb() == Verb.USE
                        && !access.ownerFacts().personal()
                        && access.ownerFacts().state() == DefinitionState.PUBLISHED;
                case Data ignored -> true;
                case Management ignored -> false;
                case Action ignored -> false;
            };
        }
    }
}
