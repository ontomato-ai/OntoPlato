package io.ontomato.dataengine.service.identityplugin;

import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.util.Collection;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamCredential;
import io.ontomato.dataengine.dataAdapter.UpstreamCredentialRequest;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.UpstreamCredential;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.util.SaTokenSession;

/**
 * Sole process-local owner of ephemeral upstream credentials obtained during external redirect
 * sign-in.
 *
 * <p>Credentials live strictly in JVM memory of {@code data-engine} and are never persisted to
 * {@code SaSession}, {@code LoginTicketStore}, PostgreSQL, or signed {@code QueryGrant} tokens.
 * Access is bound to the exact originating interactive login session and further gated by the
 * operator's {@code upstreamCredentialTargets} allowlist in {@code identity-plugins.yaml}.</p>
 */
@Component
public class UpstreamCredentialStore {

	@FunctionalInterface
	public interface ActiveSessionVerifier {
		boolean isActiveInteractiveSession(String sessionToken, String userId, String domainId);
	}

	private sealed interface CredentialEntry permits ActiveCredential, ExpiredCredential {}

	private record ActiveCredential(UpstreamCredential credential) implements CredentialEntry {}

	/** Holds zero secret material while allowing the owner to report known expiry deterministically. */
	private record ExpiredCredential(Instant expiredAt) implements CredentialEntry {}

	private record BoundCredentials(
			String pluginId,
			String userId,
			String domainId,
			ConcurrentHashMap<String, CredentialEntry> byTarget) {}

	private record PendingTicket(BoundCredentials credentials, Instant expiresAt) {}

	private record GrantOrigin(String sessionToken, String userId, String domainId, Instant expiresAt) {}

	private static final Duration REVOKED_SESSION_RETENTION = Duration.ofHours(24);

	private final IdentityPluginRegistry plugins;
	private final Clock clock;
	private final ActiveSessionVerifier sessionVerifier;

	private final ConcurrentHashMap<String, PendingTicket> pendingTickets = new ConcurrentHashMap<>();
	private final ConcurrentHashMap<String, BoundCredentials> sessionBindings = new ConcurrentHashMap<>();
	private final ConcurrentHashMap<String, GrantOrigin> grantOrigins = new ConcurrentHashMap<>();
	private final ConcurrentHashMap<String, Instant> revokedSessions = new ConcurrentHashMap<>();

	@Autowired
	public UpstreamCredentialStore(IdentityPluginRegistry plugins) {
		this(plugins, Clock.systemUTC(), UpstreamCredentialStore::verifySaTokenSession);
	}

	public UpstreamCredentialStore(
			IdentityPluginRegistry plugins,
			Clock clock,
			ActiveSessionVerifier sessionVerifier) {
		this.plugins = Objects.requireNonNull(plugins, "plugins is required");
		this.clock = Objects.requireNonNull(clock, "clock is required");
		this.sessionVerifier = Objects.requireNonNull(sessionVerifier, "sessionVerifier is required");
	}

	/** Validates plugin-returned upstream credentials before creating a login ticket or session. */
	public void validate(String pluginId, List<UpstreamCredential> credentials) {
		if (credentials == null || credentials.isEmpty()) {
			return;
		}
		IdentityPluginConfig plugin = plugins.find(pluginId).orElse(null);
		if (plugin == null || !plugin.allows(Capability.REDIRECT)) {
			return;
		}
		Set<String> seen = new HashSet<>();
		for (UpstreamCredential credential : credentials) {
			if (credential == null || !plugin.declaresUpstreamTarget(credential.target())) {
				continue;
			}
			if (!seen.add(credential.target())) {
				throw new IdentityPluginException(
						502,
						"PLUGIN_CALL_FAILED",
						"External authentication service returned duplicate upstream credential target",
						"Identity plugin [" + pluginId + "] returned duplicate upstream credential target: "
								+ credential.target());
			}
		}
	}

	public void bindPendingTicket(
			String ticket,
			String pluginId,
			String userId,
			String domainId,
			List<UpstreamCredential> credentials,
			Duration ticketTtl) {
		if (ticketTtl == null || ticketTtl.isNegative() || ticketTtl.isZero()) {
			return;
		}
		bindPendingTicket(ticket, pluginId, userId, domainId, credentials, clock.instant().plus(ticketTtl));
	}

	/**
	 * Holds authorized upstream credentials in process memory until the one-time login or
	 * domain-selection ticket is redeemed, transferred, or expires.
	 */
	public void bindPendingTicket(
			String ticket,
			String pluginId,
			String userId,
			String domainId,
			List<UpstreamCredential> credentials,
			Instant ticketExpiresAt) {
		if (ticket == null || ticket.isBlank() || credentials == null || credentials.isEmpty()) {
			return;
		}
		IdentityPluginConfig plugin = plugins.find(pluginId).orElse(null);
		if (plugin == null || !plugin.allows(Capability.REDIRECT)) {
			return;
		}
		Instant now = clock.instant();
		if (ticketExpiresAt == null || !ticketExpiresAt.isAfter(now)) {
			return;
		}
		Map<String, CredentialEntry> retained = new LinkedHashMap<>();
		for (UpstreamCredential credential : credentials) {
			if (credential == null || !plugin.declaresUpstreamTarget(credential.target())) {
				continue;
			}
			if (retained.containsKey(credential.target())) {
				throw new IdentityPluginException(
						502,
						"PLUGIN_CALL_FAILED",
						"External authentication service returned duplicate upstream credential target",
						"Identity plugin [" + pluginId + "] returned duplicate upstream credential target: "
								+ credential.target());
			}
			if (credential.expiresAt() != null && !credential.expiresAt().isAfter(now)) {
				retained.put(credential.target(), new ExpiredCredential(credential.expiresAt()));
			} else {
				retained.put(credential.target(), new ActiveCredential(credential));
			}
		}
		if (retained.isEmpty()) {
			return;
		}
		pendingTickets.put(
				ticket,
				new PendingTicket(
						new BoundCredentials(pluginId, userId, domainId, new ConcurrentHashMap<>(retained)),
						ticketExpiresAt));
	}

	public void transferPendingTicket(String oldTicket, String nextTicket, Duration nextTtl) {
		if (nextTtl == null || nextTtl.isNegative() || nextTtl.isZero()) {
			discardPendingTicket(oldTicket);
			return;
		}
		transferPendingTicket(oldTicket, nextTicket, clock.instant().plus(nextTtl));
	}

	/** Transfers pending credentials when a multi-domain ticket is exchanged for a continuation selection ticket. */
	public void transferPendingTicket(String oldTicket, String nextTicket, Instant nextExpiresAt) {
		if (oldTicket == null || oldTicket.isBlank()) {
			return;
		}
		PendingTicket pending = pendingTickets.remove(oldTicket);
		Instant now = clock.instant();
		if (pending == null || !pending.expiresAt().isAfter(now) || nextTicket == null || nextTicket.isBlank()
				|| nextExpiresAt == null || !nextExpiresAt.isAfter(now)) {
			return;
		}
		scrubExpiredEntries(pending.credentials(), now);
		if (pending.credentials().byTarget().isEmpty()) {
			return;
		}
		pendingTickets.put(nextTicket, new PendingTicket(pending.credentials(), nextExpiresAt));
	}

	/** Atomically removes and discards any pending credentials for an invalid or rejected ticket. */
	public void discardPendingTicket(String ticket) {
		if (ticket != null && !ticket.isBlank()) {
			pendingTickets.remove(ticket);
		}
	}

	/**
	 * Moves pending ticket credentials onto the newly issued interactive login token for the
	 * finalized {@code (userId, domainId)} pair.
	 */
	public void activateSessionFromTicket(String ticket, String sessionToken, String userId, String domainId) {
		if (ticket == null || ticket.isBlank()) {
			return;
		}
		PendingTicket pending = pendingTickets.remove(ticket);
		Instant now = clock.instant();
		if (pending == null || !pending.expiresAt().isAfter(now) || sessionToken == null || sessionToken.isBlank()
				|| userId == null || userId.isBlank() || domainId == null || domainId.isBlank()) {
			return;
		}
		BoundCredentials source = pending.credentials();
		if (!userId.equals(source.userId())) {
			return;
		}
		if (source.domainId() != null && !domainId.equals(source.domainId())) {
			return;
		}
		scrubExpiredEntries(source, now);
		if (source.byTarget().isEmpty()) {
			return;
		}
		sessionBindings.put(
				sessionToken,
				new BoundCredentials(source.pluginId(), userId, domainId, new ConcurrentHashMap<>(source.byTarget())));
	}

	/** Releases all process-local upstream credentials and derived grant associations for a logged-out session. */
	public void revokeSession(String sessionToken) {
		if (sessionToken == null || sessionToken.isBlank()) {
			return;
		}
		revokedSessions.put(sessionToken, clock.instant().plus(REVOKED_SESSION_RETENTION));
		sessionBindings.remove(sessionToken);
		grantOrigins.values().removeIf(origin -> sessionToken.equals(origin.sessionToken()));
	}

	/**
	 * Associates a newly issued {@code QueryGrant} ID with an originating interactive login session
	 * for the exact same {@code (userId, domainId)}. Never stores secrets in the grant token.
	 * Records the interactive session origin even when the session carries no external upstream
	 * credentials (e.g. local password, LDAP, or identity-only redirect login) so delegated grants
	 * keep accurate invocation semantics and session-revocation tracking.
	 */
	public void bindGrant(String grantJti, String sessionToken, String userId, String domainId, Instant grantExpiresAt) {
		if (grantJti == null || grantJti.isBlank() || sessionToken == null || sessionToken.isBlank()
				|| userId == null || userId.isBlank() || domainId == null || domainId.isBlank()
				|| grantExpiresAt == null) {
			return;
		}
		Instant now = clock.instant();
		if (!grantExpiresAt.isAfter(now) || isRevoked(sessionToken, now)) {
			return;
		}
		BoundCredentials binding = sessionBindings.get(sessionToken);
		if (binding != null && (!userId.equals(binding.userId()) || !domainId.equals(binding.domainId()))) {
			return;
		}
		if (!sessionVerifier.isActiveInteractiveSession(sessionToken, userId, domainId)) {
			revokeSession(sessionToken);
			return;
		}
		grantOrigins.put(grantJti, new GrantOrigin(sessionToken, userId, domainId, grantExpiresAt));
	}

	/**
	 * Propagates the originating interactive session from a parent {@code QueryGrant} to a derived
	 * child grant without crossing user/domain boundaries or extending the parent deadline.
	 */
	public void inheritGrant(
			String childJti,
			String parentJti,
			String userId,
			String domainId,
			Instant childExpiresAt) {
		if (childJti == null || childJti.isBlank() || parentJti == null || parentJti.isBlank()
				|| userId == null || userId.isBlank() || domainId == null || domainId.isBlank()
				|| childExpiresAt == null) {
			return;
		}
		GrantOrigin parent = grantOrigins.get(parentJti);
		Instant now = clock.instant();
		if (parent == null || !parent.expiresAt().isAfter(now)
				|| !userId.equals(parent.userId()) || !domainId.equals(parent.domainId())) {
			return;
		}
		Instant effectiveExpiry = childExpiresAt.isBefore(parent.expiresAt()) ? childExpiresAt : parent.expiresAt();
		bindGrant(childJti, parent.sessionToken(), userId, domainId, effectiveExpiry);
	}

	public void revokeGrant(String grantJti) {
		if (grantJti != null && !grantJti.isBlank()) {
			grantOrigins.remove(grantJti);
		}
	}

	public void revokeGrants(Collection<String> grantJtis) {
		if (grantJtis == null || grantJtis.isEmpty()) {
			return;
		}
		for (String jti : grantJtis) {
			revokeGrant(jti);
		}
	}

	/** Checks whether an originating interactive session token is still live for the same subject and domain. */
	public boolean isSessionActive(String sessionToken, String userId, String domainId) {
		if (sessionToken == null || sessionToken.isBlank() || userId == null || domainId == null) {
			return false;
		}
		if (isRevoked(sessionToken, clock.instant())) {
			return false;
		}
		boolean active = sessionVerifier.isActiveInteractiveSession(sessionToken, userId, domainId);
		if (!active) {
			revokeSession(sessionToken);
		}
		return active;
	}

	/** Resolves the originating session token bound to a live grant, if any (for cache/sample ownership checks only). */
	public Optional<String> originSessionForGrant(String grantJti, String expectedUserId, String expectedDomainId) {
		if (grantJti == null || grantJti.isBlank()) {
			return Optional.empty();
		}
		GrantOrigin origin = grantOrigins.get(grantJti);
		Instant now = clock.instant();
		if (origin == null || !origin.expiresAt().isAfter(now)) {
			if (origin != null) {
				grantOrigins.remove(grantJti, origin);
			}
			return Optional.empty();
		}
		if (!Objects.equals(expectedUserId, origin.userId()) || !Objects.equals(expectedDomainId, origin.domainId())) {
			return Optional.empty();
		}
		if (!isSessionActive(origin.sessionToken(), expectedUserId, expectedDomainId)) {
			grantOrigins.remove(grantJti, origin);
			return Optional.empty();
		}
		return Optional.of(origin.sessionToken());
	}

	/**
	 * Resolves the single upstream credential authorized for a leaf adapter call from a direct
	 * interactive session. Throws {@link DataAdapterUpstreamAuthException} with
	 * {@link DataAdapterUpstreamAuthException.Reason#CREDENTIAL_EXPIRED} when the owner knows the
	 * authorized credential has already expired.
	 */
	public Optional<DataAdapterUpstreamCredential> resolveForSession(
			String sessionToken,
			String expectedUserId,
			String expectedDomainId,
			String adapterType,
			UpstreamCredentialRequest request) {
		if (sessionToken == null || sessionToken.isBlank() || request == null) {
			return Optional.empty();
		}
		return resolveFromSessionToken(sessionToken, expectedUserId, expectedDomainId, adapterType, request);
	}

	/**
	 * Resolves the single upstream credential authorized for a leaf adapter call from a delegated
	 * same-user {@code QueryGrant}.
	 */
	public Optional<DataAdapterUpstreamCredential> resolveForGrant(
			String grantJti,
			String expectedUserId,
			String expectedDomainId,
			String adapterType,
			UpstreamCredentialRequest request) {
		if (grantJti == null || grantJti.isBlank() || request == null) {
			return Optional.empty();
		}
		Optional<String> originSession = originSessionForGrant(grantJti, expectedUserId, expectedDomainId);
		if (originSession.isEmpty()) {
			return Optional.empty();
		}
		return resolveFromSessionToken(originSession.get(), expectedUserId, expectedDomainId, adapterType, request);
	}

	private Optional<DataAdapterUpstreamCredential> resolveFromSessionToken(
			String sessionToken,
			String expectedUserId,
			String expectedDomainId,
			String adapterType,
			UpstreamCredentialRequest request) {
		if (isRevoked(sessionToken, clock.instant())) {
			return Optional.empty();
		}
		BoundCredentials binding = sessionBindings.get(sessionToken);
		if (binding == null) {
			return Optional.empty();
		}
		if (!Objects.equals(expectedUserId, binding.userId()) || !Objects.equals(expectedDomainId, binding.domainId())) {
			return Optional.empty();
		}
		if (!sessionVerifier.isActiveInteractiveSession(sessionToken, expectedUserId, expectedDomainId)) {
			revokeSession(sessionToken);
			return Optional.empty();
		}
		IdentityPluginConfig plugin = plugins.find(binding.pluginId()).orElse(null);
		if (plugin == null || !plugin.allows(Capability.REDIRECT)
				|| !plugin.allowsUpstreamTarget(request.target(), adapterType, request.destination())) {
			return Optional.empty();
		}
		CredentialEntry entry = binding.byTarget().get(request.target());
		if (entry == null) {
			return Optional.empty();
		}
		if (entry instanceof ExpiredCredential) {
			throw DataAdapterUpstreamAuthException.credentialExpired(binding.pluginId(), request.target());
		}
		UpstreamCredential credential = ((ActiveCredential) entry).credential();
		Instant now = clock.instant();
		if (credential.expiresAt() != null && !credential.expiresAt().isAfter(now)) {
			binding.byTarget().replace(request.target(), entry, new ExpiredCredential(credential.expiresAt()));
			throw DataAdapterUpstreamAuthException.credentialExpired(binding.pluginId(), credential.target());
		}
		return Optional.of(new DataAdapterUpstreamCredential(
				binding.pluginId(), credential.target(), credential.token(), credential.expiresAt()));
	}

	@Scheduled(fixedDelay = 60_000)
	public void purgeExpired() {
		Instant now = clock.instant();
		pendingTickets.values().removeIf(pending -> !pending.expiresAt().isAfter(now));
		revokedSessions.entrySet().removeIf(entry -> !entry.getValue().isAfter(now));
		Set<String> inactiveSessions = new HashSet<>();
		sessionBindings.entrySet().removeIf(entry -> {
			BoundCredentials binding = entry.getValue();
			boolean inactive = isRevoked(entry.getKey(), now)
					|| !sessionVerifier.isActiveInteractiveSession(entry.getKey(), binding.userId(), binding.domainId());
			if (inactive) {
				inactiveSessions.add(entry.getKey());
				return true;
			}
			scrubExpiredEntries(binding, now);
			return false;
		});
		grantOrigins.values().removeIf(origin -> {
			if (!origin.expiresAt().isAfter(now)
					|| isRevoked(origin.sessionToken(), now)
					|| inactiveSessions.contains(origin.sessionToken())) {
				return true;
			}
			BoundCredentials binding = sessionBindings.get(origin.sessionToken());
			if (binding != null
					&& (!origin.userId().equals(binding.userId()) || !origin.domainId().equals(binding.domainId()))) {
				return true;
			}
			if (!sessionVerifier.isActiveInteractiveSession(origin.sessionToken(), origin.userId(), origin.domainId())) {
				inactiveSessions.add(origin.sessionToken());
				return true;
			}
			return false;
		});
		for (String inactiveSession : inactiveSessions) {
			revokedSessions.putIfAbsent(inactiveSession, now.plus(REVOKED_SESSION_RETENTION));
		}
	}

	private boolean isRevoked(String sessionToken, Instant now) {
		Instant until = revokedSessions.get(sessionToken);
		if (until == null) {
			return false;
		}
		if (!until.isAfter(now)) {
			revokedSessions.remove(sessionToken, until);
			return false;
		}
		return true;
	}

	private static void scrubExpiredEntries(BoundCredentials binding, Instant now) {
		binding.byTarget().replaceAll((target, entry) -> {
			if (entry instanceof ActiveCredential active
					&& active.credential().expiresAt() != null
					&& !active.credential().expiresAt().isAfter(now)) {
				return new ExpiredCredential(active.credential().expiresAt());
			}
			return entry;
		});
	}

	private static boolean verifySaTokenSession(String sessionToken, String userId, String domainId) {
		if (sessionToken == null || sessionToken.isBlank() || SaTokenSession.isApiKeySession(sessionToken)) {
			return false;
		}
		User user = SaTokenSession.getUserByToken(sessionToken);
		return user != null
				&& user.isEnable()
				&& Objects.equals(userId, user.getId())
				&& Objects.equals(domainId, user.getDomainId());
	}
}
