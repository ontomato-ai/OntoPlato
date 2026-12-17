package io.ontomato.dataengine.dataAdapter;

import java.time.Instant;

/**
 * One verified upstream credential matched to a specific adapter target for the current execution.
 *
 * <p>Only the single credential authorized for the leaf adapter's declared target and destination is
 * ever supplied here. {@link #toString()} redacts the secret value.</p>
 */
public record DataAdapterUpstreamCredential(String pluginId, String target, String token, Instant expiresAt) {
	public DataAdapterUpstreamCredential {
		if (pluginId == null || pluginId.isBlank()) {
			throw new IllegalArgumentException("pluginId is required");
		}
		if (target == null || target.isBlank()) {
			throw new IllegalArgumentException("target is required");
		}
		if (token == null || token.isBlank()) {
			throw new IllegalArgumentException("token is required");
		}
		pluginId = pluginId.trim();
		target = target.trim();
	}

	@Override
	public String toString() {
		return "DataAdapterUpstreamCredential[pluginId=" + pluginId + ", target=" + target
				+ ", token=[REDACTED], expiresAt=" + expiresAt + "]";
	}
}
