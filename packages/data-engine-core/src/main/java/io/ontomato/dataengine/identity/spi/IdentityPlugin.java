package io.ontomato.dataengine.identity.spi;

import java.net.URI;
import java.time.Instant;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/** Entry point for a trusted plugin installed in the data engine process. */
public interface IdentityPlugin {
    Description describe();

    Instance create(Map<String, Object> settings) throws Exception;

    record Description(String pluginVersion, Map<String, String> displayName, Icon icon,
            Map<String, String> buttonLabel, Map<String, String> directoryDescription) {}

    record Icon(String type, String name, String dataUrl) {}

    record VerifiedExternalIdentity(String loginCode, String userName, String email, String mobileNumber,
            String imsAddress, String notes) {}

    /** The engine may call handlers concurrently. Handle interruption and release owned resources on close. */
    interface Instance extends AutoCloseable {
        default Optional<PasswordHandler> password() { return Optional.empty(); }
        default Optional<RedirectHandler> redirect() { return Optional.empty(); }
        default Optional<DirectoryHandler> directory() { return Optional.empty(); }

        @Override
        void close() throws Exception;
    }

    @FunctionalInterface
    interface PasswordHandler {
        /** Return empty on credential rejection. Throw on a source failure. */
        Optional<VerifiedExternalIdentity> verifyPassword(String loginCode, String password) throws Exception;
    }

    interface RedirectHandler {
        BeginResult beginLogin(BeginRequest request) throws Exception;

        /** Validate protocol state and proofs here, including the protocol's replay protection. */
        Optional<RedirectIdentity> completeLogin(CompleteRequest request) throws Exception;
    }

    record BeginRequest(URI callbackUri, String flowId, String locale, String userAgent) {}

    /** Return the query parameter that will echo the platform flow ID on the fixed callback URI. */
    record BeginResult(URI authorizationUri, String flowParameter, Map<String, String> protocolState) {}

    record CompleteRequest(URI callbackUri, Map<String, List<String>> parameters,
            Map<String, String> protocolState) {}

    /**
     * One optional upstream API credential minted during redirect login for an explicitly authorized
     * downstream target service. Never exposed to browsers or default debug output.
     */
    record UpstreamCredential(String target, String token, Instant expiresAt) {
        public UpstreamCredential {
            if (target == null || target.isBlank()) {
                throw new IllegalArgumentException("Upstream credential target is required");
            }
            if (token == null || token.isBlank()) {
                throw new IllegalArgumentException("Upstream credential token is required");
            }
            target = target.trim();
        }

        @Override
        public String toString() {
            return "UpstreamCredential[target=" + target + ", token=[REDACTED], expiresAt=" + expiresAt + "]";
        }
    }

    record RedirectIdentity(VerifiedExternalIdentity identity, String domainHint,
            List<UpstreamCredential> upstreamCredentials) {
        public RedirectIdentity(VerifiedExternalIdentity identity, String domainHint) {
            this(identity, domainHint, List.of());
        }

        public RedirectIdentity {
            upstreamCredentials = upstreamCredentials == null ? List.of() : List.copyOf(upstreamCredentials);
        }

        @Override
        public String toString() {
            return "RedirectIdentity[identity=" + identity + ", domainHint=" + domainHint
                    + ", upstreamCredentialTargets="
                    + upstreamCredentials.stream().map(UpstreamCredential::target).toList() + "]";
        }
    }

    @FunctionalInterface
    interface DirectoryHandler {
        DirectorySnapshot readDirectory(Set<String> targetDomainIds) throws Exception;
    }
}
