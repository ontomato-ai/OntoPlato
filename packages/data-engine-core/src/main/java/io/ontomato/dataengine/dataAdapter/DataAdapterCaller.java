package io.ontomato.dataengine.dataAdapter;

/**
 * Stable platform identity of the effective data-access caller for one adapter execution.
 *
 * <p>Display names are intentionally excluded as identity keys. Whether {@code loginCode} maps to
 * an external system's user identifier is decided by deployment/plugin configuration rather than
 * assumed by the platform.</p>
 */
public record DataAdapterCaller(String domainId, String userId, String loginCode) {
	public DataAdapterCaller {
		if (domainId == null || domainId.isBlank()) {
			throw new IllegalArgumentException("domainId is required");
		}
		if (userId == null || userId.isBlank()) {
			throw new IllegalArgumentException("userId is required");
		}
		domainId = domainId.trim();
		userId = userId.trim();
		loginCode = (loginCode == null || loginCode.isBlank()) ? null : loginCode.trim();
	}
}
