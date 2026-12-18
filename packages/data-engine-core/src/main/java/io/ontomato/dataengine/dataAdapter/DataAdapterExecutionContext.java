package io.ontomato.dataengine.dataAdapter;

import java.util.Objects;
import java.util.Optional;

/**
 * Immutable per-invocation execution context passed explicitly to leaf {@link DataAdapter} reads.
 *
 * <p>Carries the platform-verified effective data-access caller (when one exists), how the read was
 * invoked, and the single upstream user credential matched to this leaf adapter (if any). Never
 * stored in thread-locals, connection objects, or shared adapter instances.</p>
 */
public final class DataAdapterExecutionContext {

	public enum InvocationKind {
		/** Direct interactive user session (not an API Key session). */
		INTERACTIVE_USER,
		/** Same-user delegated read (e.g. agent, function, or metric) traceable to an interactive login. */
		DELEGATED_USER,
		/** Non-interactive user-scoped read (API Key, schedule, workflow, independent agent, share link). */
		NON_INTERACTIVE_USER,
		/** Platform-internal system read without a user subject (e.g. derived attribute source lookup). */
		SYSTEM
	}

	private final String domainId;
	private final InvocationKind invocationKind;
	private final DataAdapterCaller caller;
	private final DataAdapterUpstreamCredential upstreamCredential;

	private DataAdapterExecutionContext(
			String domainId,
			InvocationKind invocationKind,
			DataAdapterCaller caller,
			DataAdapterUpstreamCredential upstreamCredential) {
		if (domainId == null || domainId.isBlank()) {
			throw new IllegalArgumentException("domainId is required");
		}
		if (invocationKind == null) {
			throw new IllegalArgumentException("invocationKind is required");
		}
		if (invocationKind == InvocationKind.SYSTEM) {
			if (caller != null || upstreamCredential != null) {
				throw new IllegalArgumentException("SYSTEM execution context cannot carry caller or upstream credentials");
			}
		} else {
			if (caller == null) {
				throw new IllegalArgumentException("caller is required for " + invocationKind);
			}
			if (!domainId.trim().equals(caller.domainId())) {
				throw new IllegalArgumentException("caller.domainId must match context domainId");
			}
			if (invocationKind == InvocationKind.NON_INTERACTIVE_USER && upstreamCredential != null) {
				throw new IllegalArgumentException("NON_INTERACTIVE_USER cannot carry interactive upstream credentials");
			}
		}
		this.domainId = domainId.trim();
		this.invocationKind = invocationKind;
		this.caller = caller;
		this.upstreamCredential = upstreamCredential;
	}

	public static DataAdapterExecutionContext system(String domainId) {
		return new DataAdapterExecutionContext(domainId, InvocationKind.SYSTEM, null, null);
	}

	public static DataAdapterExecutionContext of(
			String domainId,
			InvocationKind invocationKind,
			DataAdapterCaller caller,
			DataAdapterUpstreamCredential upstreamCredential) {
		return new DataAdapterExecutionContext(domainId, invocationKind, caller, upstreamCredential);
	}

	public String domainId() {
		return domainId;
	}

	public InvocationKind invocationKind() {
		return invocationKind;
	}

	public Optional<DataAdapterCaller> caller() {
		return Optional.ofNullable(caller);
	}

	public Optional<DataAdapterUpstreamCredential> upstreamCredential() {
		return Optional.ofNullable(upstreamCredential);
	}

	public DataAdapterExecutionContext withUpstreamCredential(DataAdapterUpstreamCredential credential) {
		return new DataAdapterExecutionContext(domainId, invocationKind, caller, credential);
	}

	public DataAdapterExecutionContext withoutUpstreamCredential() {
		return upstreamCredential == null
				? this
				: new DataAdapterExecutionContext(domainId, invocationKind, caller, null);
	}

	@Override
	public boolean equals(Object o) {
		if (this == o) {
			return true;
		}
		if (!(o instanceof DataAdapterExecutionContext other)) {
			return false;
		}
		return domainId.equals(other.domainId)
				&& invocationKind == other.invocationKind
				&& Objects.equals(caller, other.caller)
				&& Objects.equals(upstreamCredential, other.upstreamCredential);
	}

	@Override
	public int hashCode() {
		return Objects.hash(domainId, invocationKind, caller, upstreamCredential);
	}

	@Override
	public String toString() {
		return "DataAdapterExecutionContext[domainId=" + domainId
				+ ", invocationKind=" + invocationKind
				+ ", caller=" + caller
				+ ", upstreamCredential=" + upstreamCredential + "]";
	}
}
