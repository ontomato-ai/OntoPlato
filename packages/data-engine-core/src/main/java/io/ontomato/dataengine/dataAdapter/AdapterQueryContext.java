package io.ontomato.dataengine.dataAdapter;

import java.util.Objects;
import java.util.Optional;

/**
 * Engine-internal read execution context carried explicitly along DSL execution and routing paths.
 *
 * <p>Resolves at most one {@link DataAdapterUpstreamCredential} per concrete leaf adapter after
 * routing, using the leaf adapter's configured {@code adapterType} and
 * {@link DataAdapter#upstreamCredentialRequest()}.</p>
 */
public final class AdapterQueryContext {

	@FunctionalInterface
	public interface UpstreamCredentialLookup {
		UpstreamCredentialLookup NONE = (adapterType, request) -> Optional.empty();
		Optional<DataAdapterUpstreamCredential> resolve(String adapterType, UpstreamCredentialRequest request);
	}

	@FunctionalInterface
	public interface SessionLivenessCheck {
		SessionLivenessCheck ALWAYS_ACTIVE = () -> true;
		boolean isActive();
	}

	private final DataAdapterExecutionContext baseContext;
	private final String adapterType;
	private final UpstreamCredentialLookup credentialLookup;
	private final String originSessionToken;
	private final SessionLivenessCheck sessionLiveness;

	public AdapterQueryContext(
			DataAdapterExecutionContext baseContext,
			String adapterType,
			UpstreamCredentialLookup credentialLookup,
			String originSessionToken,
			SessionLivenessCheck sessionLiveness) {
		this.baseContext = Objects.requireNonNull(baseContext, "baseContext is required").withoutUpstreamCredential();
		this.adapterType = adapterType;
		this.credentialLookup = credentialLookup == null ? UpstreamCredentialLookup.NONE : credentialLookup;
		this.originSessionToken = originSessionToken;
		this.sessionLiveness = sessionLiveness == null ? SessionLivenessCheck.ALWAYS_ACTIVE : sessionLiveness;
	}

	public static AdapterQueryContext system(String domainId, String adapterType) {
		return new AdapterQueryContext(
				DataAdapterExecutionContext.system(domainId),
				adapterType,
				UpstreamCredentialLookup.NONE,
				null,
				SessionLivenessCheck.ALWAYS_ACTIVE);
	}

	public static AdapterQueryContext forContext(DataAdapterExecutionContext context) {
		DataAdapterExecutionContext safe = Objects.requireNonNull(context, "context is required");
		UpstreamCredentialLookup lookup = safe.upstreamCredential().isPresent()
				? (type, req) -> req != null && safe.upstreamCredential().get().target().equals(req.target())
						? safe.upstreamCredential()
						: Optional.empty()
				: UpstreamCredentialLookup.NONE;
		return new AdapterQueryContext(
				safe.withoutUpstreamCredential(),
				null,
				lookup,
				null,
				SessionLivenessCheck.ALWAYS_ACTIVE);
	}

	public DataAdapterExecutionContext baseContext() {
		return baseContext;
	}

	public String adapterType() {
		return adapterType;
	}

	public String originSessionToken() {
		return originSessionToken;
	}

	public boolean isOriginSessionActive() {
		return sessionLiveness.isActive();
	}

	public AdapterQueryContext withAdapterType(String leafAdapterType) {
		if (Objects.equals(this.adapterType, leafAdapterType)) {
			return this;
		}
		return new AdapterQueryContext(baseContext, leafAdapterType, credentialLookup, originSessionToken, sessionLiveness);
	}

	public DataAdapterExecutionContext resolveForLeaf(DataAdapter leafAdapter) {
		Optional<UpstreamCredentialRequest> request = leafAdapter == null
				? Optional.empty()
				: leafAdapter.upstreamCredentialRequest();
		if (request == null || request.isEmpty()) {
			return baseContext;
		}
		Optional<DataAdapterUpstreamCredential> credential = credentialLookup.resolve(adapterType, request.get());
		return credential == null || credential.isEmpty()
				? baseContext
				: baseContext.withUpstreamCredential(credential.get());
	}

	@Override
	public String toString() {
		return "AdapterQueryContext[baseContext=" + baseContext + ", adapterType=" + adapterType + "]";
	}
}
