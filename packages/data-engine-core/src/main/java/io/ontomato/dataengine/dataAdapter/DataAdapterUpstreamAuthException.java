package io.ontomato.dataengine.dataAdapter;

/**
 * Structured upstream authentication or authorization failure raised during data adapter execution.
 *
 * <p>Adapters must classify upstream authentication expiry/rejection separately from data access
 * denial and upstream service unavailability, and must never include raw tokens or credentials in
 * the message. The platform surfaces these failures without forcibly clearing a still-valid local
 * login session.</p>
 */
public final class DataAdapterUpstreamAuthException extends RuntimeException {

	public enum Reason {
		CREDENTIAL_REQUIRED("UPSTREAM_CREDENTIAL_REQUIRED"),
		CREDENTIAL_EXPIRED("UPSTREAM_CREDENTIAL_EXPIRED"),
		AUTHENTICATION_REJECTED("UPSTREAM_AUTH_REJECTED"),
		ACCESS_DENIED("UPSTREAM_ACCESS_DENIED"),
		SERVICE_UNAVAILABLE("UPSTREAM_SERVICE_UNAVAILABLE");

		private final String code;

		Reason(String code) {
			this.code = code;
		}

		public String code() {
			return code;
		}
	}

	private final Reason reason;
	private final String pluginId;
	private final String target;

	public DataAdapterUpstreamAuthException(Reason reason, String pluginId, String target, String message) {
		this(reason, pluginId, target, message, null);
	}

	public DataAdapterUpstreamAuthException(Reason reason, String pluginId, String target, String message, Throwable cause) {
		super(message, cause);
		if (reason == null) {
			throw new IllegalArgumentException("reason is required");
		}
		this.reason = reason;
		this.pluginId = normalize(pluginId);
		this.target = normalize(target);
	}

	public static DataAdapterUpstreamAuthException credentialRequired(String target) {
		return new DataAdapterUpstreamAuthException(
				Reason.CREDENTIAL_REQUIRED,
				null,
				target,
				"This data source requires an active external sign-in credential; sign in via SSO and try again.");
	}

	public static DataAdapterUpstreamAuthException credentialExpired(String pluginId, String target) {
		String hint = normalize(pluginId) == null
				? "Your external data credential has expired; sign in again via SSO."
				: "Your external data credential from '" + pluginId.trim() + "' has expired; sign in again via SSO.";
		return new DataAdapterUpstreamAuthException(Reason.CREDENTIAL_EXPIRED, pluginId, target, hint);
	}

	public static DataAdapterUpstreamAuthException authenticationRejected(String pluginId, String target) {
		String hint = normalize(pluginId) == null
				? "The upstream data service rejected your external credential; sign in again via SSO."
				: "The upstream data service rejected your external credential from '" + pluginId.trim()
						+ "'; sign in again via SSO.";
		return new DataAdapterUpstreamAuthException(Reason.AUTHENTICATION_REJECTED, pluginId, target, hint);
	}

	public static DataAdapterUpstreamAuthException accessDenied(String target) {
		return new DataAdapterUpstreamAuthException(
				Reason.ACCESS_DENIED,
				null,
				target,
				"The upstream data service denied access for the current user.");
	}

	public static DataAdapterUpstreamAuthException serviceUnavailable(String target, Throwable cause) {
		return new DataAdapterUpstreamAuthException(
				Reason.SERVICE_UNAVAILABLE,
				null,
				target,
				"The upstream data service is temporarily unavailable.",
				cause);
	}

	public Reason reason() {
		return reason;
	}

	public String code() {
		return reason.code();
	}

	public String pluginId() {
		return pluginId;
	}

	public String target() {
		return target;
	}

	private static String normalize(String value) {
		return value == null || value.isBlank() ? null : value.trim();
	}
}
