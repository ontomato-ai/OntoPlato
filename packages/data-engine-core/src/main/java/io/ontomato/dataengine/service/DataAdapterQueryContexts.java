package io.ontomato.dataengine.service;

import java.util.Objects;
import java.util.Optional;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Component;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext.SessionLivenessCheck;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext.UpstreamCredentialLookup;
import io.ontomato.dataengine.dataAdapter.DataAdapterCaller;
import io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext;
import io.ontomato.dataengine.dataAdapter.DataAdapterExecutionContext.InvocationKind;
import io.ontomato.dataengine.service.identityplugin.UpstreamCredentialStore;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.service.sys.impl.DomainMembershipSvc;
import io.ontomato.dataengine.util.SaTokenSession;

/**
 * Single owner that translates verified platform call authority into an explicit
 * {@link AdapterQueryContext} for read execution.
 *
 * <p>Never resolves an online session by {@code userId}: interactive upstream credentials are
 * eligible only when the current call itself is bound to an active interactive login session or a
 * same-user {@code QueryGrant} traceable to one.</p>
 */
@Component
public class DataAdapterQueryContexts {

	private final UpstreamCredentialStore upstreamCredentials;
	private final DomainMembershipSvc memberships;

	@Autowired
	public DataAdapterQueryContexts(
			@Autowired(required = false) UpstreamCredentialStore upstreamCredentials,
			@Autowired(required = false) DomainMembershipSvc memberships) {
		this.upstreamCredentials = upstreamCredentials;
		this.memberships = memberships;
	}

	public AdapterQueryContext system(String domainId, String adapterType) {
		return AdapterQueryContext.system(domainId, adapterType);
	}

	public AdapterQueryContext fromAccess(QueryAccessService.Access access, String adapterType) {
		if (access == null || access.user() == null) {
			throw new IllegalArgumentException("access with user is required");
		}
		User user = access.user();
		String domainId = user.getDomainId();
		DataAdapterCaller caller = buildCaller(user, domainId, access.hasSyntheticLoginCode());
		boolean samePrincipal = access.canPropagateUpstreamCredentials();

		if (access.grant() != null) {
			String grantJti = access.grant().getString("jti");
			if (!samePrincipal || upstreamCredentials == null || grantJti == null) {
				return nonInteractive(domainId, caller, adapterType);
			}
			String originSession = upstreamCredentials
					.originSessionForGrant(grantJti, caller.userId(), domainId)
					.orElse(null);
			if (originSession == null) {
				return nonInteractive(domainId, caller, adapterType);
			}
			UpstreamCredentialLookup lookup = (leafType, request) -> upstreamCredentials.resolveForGrant(
					grantJti, caller.userId(), domainId, leafType, request);
			SessionLivenessCheck liveness = () -> upstreamCredentials
					.originSessionForGrant(grantJti, caller.userId(), domainId)
					.isPresent();
			return new AdapterQueryContext(
					DataAdapterExecutionContext.of(domainId, InvocationKind.DELEGATED_USER, caller, null),
					adapterType,
					lookup,
					originSession,
					liveness);
		}

		if (samePrincipal && access.originSessionToken() != null && !access.originSessionToken().isBlank()) {
			return interactive(domainId, caller, access.originSessionToken(), adapterType);
		}
		return nonInteractive(domainId, caller, adapterType);
	}

	public AdapterQueryContext fromUser(User user, String adapterType) {
		return fromUser(user, null, adapterType);
	}

	public AdapterQueryContext fromUser(User user, ExecutionTarget target, String adapterType) {
		if (user == null) {
			return null;
		}
		String domainId = user.getDomainId();
		if (domainId == null || domainId.isBlank()) {
			return null;
		}
		DataAdapterCaller caller = buildCaller(user, domainId, user instanceof QueryAccessService.GrantUser);
		boolean samePrincipal = target == null
				|| PythonAuthority.samePrincipal(user.getId(), target.executionUserId(), target.initiatorUserId());
		if (samePrincipal) {
			String interactiveToken = SaTokenSession.currentInteractiveTokenFor(user.getId(), domainId);
			if (interactiveToken != null) {
				return interactive(domainId, caller, interactiveToken, adapterType);
			}
		}
		return nonInteractive(domainId, caller, adapterType);
	}

	public AdapterQueryContext fromUserWithSessionToken(
			User user,
			String interactiveSessionToken,
			boolean samePrincipal,
			String adapterType) {
		if (user == null || user.getDomainId() == null || user.getDomainId().isBlank()) {
			return null;
		}
		String domainId = user.getDomainId();
		DataAdapterCaller caller = buildCaller(user, domainId, user instanceof QueryAccessService.GrantUser);
		if (samePrincipal && interactiveSessionToken != null && !interactiveSessionToken.isBlank()) {
			return interactive(domainId, caller, interactiveSessionToken, adapterType);
		}
		return nonInteractive(domainId, caller, adapterType);
	}

	private AdapterQueryContext interactive(
			String domainId,
			DataAdapterCaller caller,
			String sessionToken,
			String adapterType) {
		UpstreamCredentialLookup lookup = upstreamCredentials == null
				? UpstreamCredentialLookup.NONE
				: (leafType, request) -> upstreamCredentials.resolveForSession(
						sessionToken, caller.userId(), domainId, leafType, request);
		SessionLivenessCheck liveness = upstreamCredentials == null
				? () -> SaTokenSession.isInteractiveToken(sessionToken)
				: () -> upstreamCredentials.isSessionActive(sessionToken, caller.userId(), domainId);
		InvocationKind kind = SaTokenSession.isAgentExecutionRequest()
				? InvocationKind.DELEGATED_USER
				: InvocationKind.INTERACTIVE_USER;
		return new AdapterQueryContext(
				DataAdapterExecutionContext.of(domainId, kind, caller, null),
				adapterType,
				lookup,
				sessionToken,
				liveness);
	}

	private AdapterQueryContext nonInteractive(String domainId, DataAdapterCaller caller, String adapterType) {
		return new AdapterQueryContext(
				DataAdapterExecutionContext.of(domainId, InvocationKind.NON_INTERACTIVE_USER, caller, null),
				adapterType,
				UpstreamCredentialLookup.NONE,
				null,
				SessionLivenessCheck.ALWAYS_ACTIVE);
	}

	private DataAdapterCaller buildCaller(User user, String domainId, boolean syntheticLoginCode) {
		String userId = user.getId();
		String loginCode = user.getLoginCode();
		if (syntheticLoginCode || loginCode == null || loginCode.isBlank()) {
			loginCode = resolveVerifiedLoginCode(userId, domainId);
		}
		return new DataAdapterCaller(domainId, userId, loginCode);
	}

	private String resolveVerifiedLoginCode(String userId, String domainId) {
		if (memberships == null || userId == null || userId.isBlank() || domainId == null || domainId.isBlank()) {
			return null;
		}
		UserDetail detail = memberships.identity(userId, domainId);
		if (detail == null || detail.getLoginCode() == null || detail.getLoginCode().isBlank()) {
			return null;
		}
		return detail.getLoginCode();
	}

	public static Optional<String> resolveAdapterType(String configuredAdapterType) {
		return configuredAdapterType == null || configuredAdapterType.isBlank()
				? Optional.empty()
				: Optional.of(configuredAdapterType.trim());
	}

	public static AdapterQueryContext forDomainOrFallback(
			AdapterQueryContext explicit,
			String domainId,
			String adapterType) {
		if (explicit != null) {
			return Objects.equals(explicit.adapterType(), adapterType)
					? explicit
					: explicit.withAdapterType(adapterType);
		}
		return AdapterQueryContext.system(domainId, adapterType);
	}
}
