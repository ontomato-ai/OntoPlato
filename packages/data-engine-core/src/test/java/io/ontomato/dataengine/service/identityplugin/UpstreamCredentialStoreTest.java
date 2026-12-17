package io.ontomato.dataengine.service.identityplugin;

import static org.junit.jupiter.api.Assertions.*;

import java.net.URI;
import java.time.Clock;
import java.time.Duration;
import java.time.Instant;
import java.time.ZoneId;
import java.time.ZoneOffset;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.concurrent.atomic.AtomicReference;

import org.junit.jupiter.api.Test;
import org.springframework.core.env.StandardEnvironment;

import io.ontomato.dataengine.dataAdapter.DataAdapterCaller;
import io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext;
import io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext.InvocationKind;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException.Reason;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamCredential;
import io.ontomato.dataengine.dataAdapter.UpstreamCredentialRequest;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.RedirectIdentity;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.UpstreamCredential;
import io.ontomato.dataengine.identity.spi.IdentityPlugin.VerifiedExternalIdentity;
import io.ontomato.dataengine.service.QueryAccessService;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.AuthPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Capability;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.DirectoryPolicy;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.Timeouts;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig.UpstreamCredentialTarget;

/**
 * Verifies process-local upstream credential ownership, operator allowlist enforcement, ticket
 * handoff, same-user grant inheritance, expiry/logout/restart invalidation, and secret redaction.
 */
class UpstreamCredentialStoreTest {

	private static final class MutableClock extends Clock {
		private final AtomicReference<Instant> current;

		MutableClock(Instant initial) {
			this.current = new AtomicReference<>(initial);
		}

		void advance(Duration delta) {
			current.updateAndGet(now -> now.plus(delta));
		}

		@Override
		public ZoneId getZone() {
			return ZoneOffset.UTC;
		}

		@Override
		public Clock withZone(ZoneId zone) {
			return this;
		}

		@Override
		public Instant instant() {
			return current.get();
		}
	}

	private static IdentityPluginRegistry registryWith(UpstreamCredentialTarget... targets) {
		IdentityPluginConfig config = new IdentityPluginConfig(
				"partner-sso",
				true,
				10,
				Set.of(Capability.REDIRECT),
				Timeouts.defaults(),
				AuthPolicy.defaults(),
				DirectoryPolicy.defaults(),
				Map.of(),
				List.of(targets));
		return new IdentityPluginRegistry(List.of(config), null, null, new StandardEnvironment(), "");
	}

	@Test
	void operatorTargetBindingEnforcesAdapterTypeAndExactBaseUrlPrefix() {
		UpstreamCredentialTarget target = new UpstreamCredentialTarget(
				"partner-ontology",
				Set.of("partner-api"),
				Set.of("https://ontology.partner.example/api/v1"));

		assertTrue(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1")));
		assertTrue(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/query")));
		assertTrue(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example:443/api/v1/query")));

		// Wrong target name or wrong adapter type is refused.
		assertFalse(target.matches("other-target", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/query")));
		assertFalse(target.matches("partner-ontology", "postgresql",
				URI.create("https://ontology.partner.example/api/v1/query")));

		// Scheme, host, port, sibling path prefix, userinfo, and traversal/encoding tampering are refused.
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("http://ontology.partner.example/api/v1/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://evil.example/api/v1/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example:8443/api/v1/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v10/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://user@ontology.partner.example/api/v1/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/../v2/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/%2e%2e/v2/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/%2E%2E/v2/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/%2fquery")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/%5cquery")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/%5C..%5Cv2")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/..;/v2/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1;jsessionid=1/query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1//query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/./query")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/.")));
		assertFalse(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/..")));
		// Legitimate filenames or version dots remain allowed.
		assertTrue(target.matches("partner-ontology", "partner-api",
				URI.create("https://ontology.partner.example/api/v1/items.json")));
	}

	@Test
	void credentialLessInteractiveSessionsTrackGrantOriginAcrossPurgeAndRevoke() {
		Instant t0 = Instant.parse("2026-12-17T08:00:00Z");
		MutableClock clock = new MutableClock(t0);
		Set<String> activeSessions = ConcurrentHashMap.newKeySet();
		activeSessions.add("sess-local|u-alice|domain-a");
		IdentityPluginRegistry registry = registryWith(new UpstreamCredentialTarget(
				"partner-ontology",
				Set.of("partner-api"),
				Set.of("https://ontology.partner.example/api")));
		UpstreamCredentialStore store = new UpstreamCredentialStore(
				registry, clock, (tk, uid, dom) -> activeSessions.contains(tk + "|" + uid + "|" + dom));
		UpstreamCredentialRequest request = new UpstreamCredentialRequest(
				"partner-ontology", URI.create("https://ontology.partner.example/api/dsl"));

		store.bindGrant("grant-local-parent", "sess-local", "u-alice", "domain-a", t0.plusSeconds(120));
		store.inheritGrant("grant-local-child", "grant-local-parent", "u-alice", "domain-a", t0.plusSeconds(60));

		// purgeExpired must keep credential-less grantOrigins alive until grant expiry or revocation.
		clock.advance(Duration.ofSeconds(30));
		store.purgeExpired();
		assertEquals(Optional.of("sess-local"), store.originSessionForGrant("grant-local-parent", "u-alice", "domain-a"));
		assertEquals(Optional.of("sess-local"), store.originSessionForGrant("grant-local-child", "u-alice", "domain-a"));
		assertTrue(store.resolveForGrant("grant-local-parent", "u-alice", "domain-a", "partner-api", request).isEmpty());

		// Revoking the session immediately invalidates isSessionActive and evicts derived grants,
		// even if the backing verifier still considers the token active.
		store.revokeSession("sess-local");
		assertFalse(store.isSessionActive("sess-local", "u-alice", "domain-a"));
		assertTrue(store.originSessionForGrant("grant-local-parent", "u-alice", "domain-a").isEmpty());
		assertTrue(store.originSessionForGrant("grant-local-child", "u-alice", "domain-a").isEmpty());

		// A revoked session cannot bind new grants either.
		store.bindGrant("grant-after-revoke", "sess-local", "u-alice", "domain-a", t0.plusSeconds(120));
		assertTrue(store.originSessionForGrant("grant-after-revoke", "u-alice", "domain-a").isEmpty());
	}

	@Test
	void yamlParsingLoadsUpstreamCredentialTargetsAndRejectsInvalidUrls() {
		String yaml = """
				plugins:
				  - id: partner-sso
				    enabled: true
				    allowedCapabilities: [redirect]
				    upstreamCredentialTargets:
				      - target: partner-ontology
				        adapterTypes: [partner-api]
				        allowedBaseUrls:
				          - https://ontology.partner.example/api
				    settings: {}
				""";
		List<IdentityPluginConfig> parsed = IdentityPluginRegistry.parseDocument(yaml, new StandardEnvironment());
		assertEquals(1, parsed.size());
		IdentityPluginConfig plugin = parsed.getFirst();
		assertTrue(plugin.declaresUpstreamTarget("partner-ontology"));
		assertTrue(plugin.allowsUpstreamTarget(
				"partner-ontology", "partner-api", URI.create("https://ontology.partner.example/api/query")));
		assertFalse(plugin.allowsUpstreamTarget(
				"partner-ontology", "partner-api", URI.create("https://attacker.example/api/query")));

		String invalidYaml = """
				plugins:
				  - id: partner-sso
				    enabled: true
				    allowedCapabilities: [redirect]
				    upstreamCredentialTargets:
				      - target: partner-ontology
				        adapterTypes: [partner-api]
				        allowedBaseUrls:
				          - https://user:pass@ontology.partner.example/api
				""";
		assertThrows(IllegalArgumentException.class,
				() -> IdentityPluginRegistry.parseDocument(invalidYaml, new StandardEnvironment()));
	}

	@Test
	void ticketTransferActivationGrantInheritanceAndRevocationFollowExactSessionAndOwnerDeadlines() {
		Instant t0 = Instant.parse("2026-12-17T08:00:00Z");
		MutableClock clock = new MutableClock(t0);
		Set<String> activeSessions = ConcurrentHashMap.newKeySet();
		IdentityPluginRegistry registry = registryWith(new UpstreamCredentialTarget(
				"partner-ontology",
				Set.of("partner-api"),
				Set.of("https://ontology.partner.example/api")));
		UpstreamCredentialStore store = new UpstreamCredentialStore(
				registry, clock, (sessionToken, userId, domainId) -> activeSessions.contains(sessionToken + "|" + userId + "|" + domainId));

		UpstreamCredentialRequest request = new UpstreamCredentialRequest(
				"partner-ontology", URI.create("https://ontology.partner.example/api/dsl"));

		// Undeclared target is ignored; duplicate declared target is rejected before ticket issuance.
		assertThrows(IdentityPluginException.class, () -> store.validate("partner-sso", List.of(
				new UpstreamCredential("partner-ontology", "tok-1", t0.plusSeconds(300)),
				new UpstreamCredential("partner-ontology", "tok-2", t0.plusSeconds(300)))));

		// Multi-domain selection ticket -> reissued continuation ticket -> final session activation.
		store.bindPendingTicket(
				"ticket-1",
				"partner-sso",
				"u-alice",
				null,
				List.of(
						new UpstreamCredential("partner-ontology", "secret-alice-token", t0.plusSeconds(120)),
						new UpstreamCredential("undeclared-target", "ignored-token", t0.plusSeconds(120))),
				Duration.ofSeconds(60));
		store.transferPendingTicket("ticket-1", "ticket-2", Duration.ofSeconds(60));

		// Old ticket is atomically consumed and cannot activate a session.
		activeSessions.add("sess-old|u-alice|domain-a");
		store.activateSessionFromTicket("ticket-1", "sess-old", "u-alice", "domain-a");
		assertTrue(store.resolveForSession("sess-old", "u-alice", "domain-a", "partner-api", request).isEmpty());

		// Continuation ticket activates the chosen domain session.
		activeSessions.add("sess-alice|u-alice|domain-a");
		store.activateSessionFromTicket("ticket-2", "sess-alice", "u-alice", "domain-a");

		DataAdapterUpstreamCredential resolved = store.resolveForSession(
				"sess-alice", "u-alice", "domain-a", "partner-api", request).orElseThrow();
		assertEquals("partner-sso", resolved.pluginId());
		assertEquals("partner-ontology", resolved.target());
		assertEquals("secret-alice-token", resolved.token());

		// Untrusted adapterType or tampered URL receives nothing even for the same active session.
		assertTrue(store.resolveForSession("sess-alice", "u-alice", "domain-a", "postgresql", request).isEmpty());
		assertTrue(store.resolveForSession(
				"sess-alice", "u-alice", "domain-a", "partner-api",
				new UpstreamCredentialRequest("partner-ontology", URI.create("https://evil.example/api/dsl"))).isEmpty());

		// Same-user grant binding & child inheritance work within the same user and domain only.
		store.bindGrant("grant-parent", "sess-alice", "u-alice", "domain-a", t0.plusSeconds(90));
		store.inheritGrant("grant-child", "grant-parent", "u-alice", "domain-a", t0.plusSeconds(300));
		store.inheritGrant("grant-cross-user", "grant-parent", "u-bob", "domain-a", t0.plusSeconds(60));
		store.inheritGrant("grant-cross-domain", "grant-parent", "u-alice", "domain-b", t0.plusSeconds(60));

		assertEquals("secret-alice-token",
				store.resolveForGrant("grant-parent", "u-alice", "domain-a", "partner-api", request).orElseThrow().token());
		assertEquals("secret-alice-token",
				store.resolveForGrant("grant-child", "u-alice", "domain-a", "partner-api", request).orElseThrow().token());
		assertTrue(store.resolveForGrant("grant-cross-user", "u-bob", "domain-a", "partner-api", request).isEmpty());
		assertTrue(store.resolveForGrant("grant-cross-domain", "u-alice", "domain-b", "partner-api", request).isEmpty());

		// Child grant cannot extend beyond parent grant expiry (t0 + 90s).
		clock.advance(Duration.ofSeconds(95));
		assertTrue(store.resolveForGrant("grant-child", "u-alice", "domain-a", "partner-api", request).isEmpty());

		// Direct session still works until upstream expires at t0 + 120s.
		assertEquals("secret-alice-token",
				store.resolveForSession("sess-alice", "u-alice", "domain-a", "partner-api", request).orElseThrow().token());

		// Past upstream expiry: purgeExpired scrubs secret material and owner still reports CREDENTIAL_EXPIRED.
		clock.advance(Duration.ofSeconds(30));
		store.purgeExpired();
		DataAdapterUpstreamAuthException expired = assertThrows(
				DataAdapterUpstreamAuthException.class,
				() -> store.resolveForSession("sess-alice", "u-alice", "domain-a", "partner-api", request));
		assertEquals(Reason.CREDENTIAL_EXPIRED, expired.reason());
		assertEquals("UPSTREAM_CREDENTIAL_EXPIRED", expired.code());
		assertEquals("partner-sso", expired.pluginId());
		assertFalse(expired.getMessage().contains("secret-alice-token"));

		// Logout revokes session and derived grant immediately.
		store.revokeSession("sess-alice");
		assertTrue(store.resolveForSession("sess-alice", "u-alice", "domain-a", "partner-api", request).isEmpty());

		// Simulated engine restart (fresh in-memory store): local session may still be active,
		// but no upstream credential exists and nothing borrows another session.
		UpstreamCredentialStore afterRestart = new UpstreamCredentialStore(
				registry, clock, (sessionToken, userId, domainId) -> activeSessions.contains(sessionToken + "|" + userId + "|" + domainId));
		assertTrue(afterRestart.resolveForSession("sess-alice", "u-alice", "domain-a", "partner-api", request).isEmpty());
	}

	@Test
	void legacyTwoArgRedirectIdentityRemainsCompatibleAndAllPublicToStringsRedactSecrets() {
		VerifiedExternalIdentity id = new VerifiedExternalIdentity("alice", "Alice", null, null, null, null);
		RedirectIdentity legacy = new RedirectIdentity(id, "domain-a");
		assertTrue(legacy.upstreamCredentials().isEmpty());

		UpstreamCredential cred = new UpstreamCredential("partner-ontology", "TOP-SECRET-VALUE", Instant.parse("2026-12-17T10:00:00Z"));
		RedirectIdentity withCred = new RedirectIdentity(id, "domain-a", List.of(cred));
		assertFalse(cred.toString().contains("TOP-SECRET-VALUE"));
		assertFalse(withCred.toString().contains("TOP-SECRET-VALUE"));

		DataAdapterUpstreamCredential adapterCred = new DataAdapterUpstreamCredential(
				"partner-sso", "partner-ontology", "TOP-SECRET-VALUE", Instant.parse("2026-12-17T10:00:00Z"));
		DataAdapterExecutionContext ctx = DataAdapterExecutionContext.of(
				"domain-a",
				InvocationKind.INTERACTIVE_USER,
				new DataAdapterCaller("domain-a", "u-1", "alice"),
				adapterCred);
		assertFalse(adapterCred.toString().contains("TOP-SECRET-VALUE"));
		assertFalse(ctx.toString().contains("TOP-SECRET-VALUE"));

		QueryAccessService.Access access = new QueryAccessService.Access(
				new QueryAccessService.GrantUser("u-1", "domain-a"), null, null, "grant-jwt-secret", null)
				.withOriginSessionToken("sa-token-session-secret");
		assertFalse(access.toString().contains("grant-jwt-secret"));
		assertFalse(access.toString().contains("sa-token-session-secret"));
	}
}
