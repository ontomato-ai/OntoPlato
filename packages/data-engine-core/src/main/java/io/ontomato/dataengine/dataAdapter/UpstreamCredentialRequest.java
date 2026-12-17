package io.ontomato.dataengine.dataAdapter;

import java.net.URI;

/**
 * Target and concrete endpoint destination declared by a leaf {@link DataAdapter} that wants to
 * receive an operator-authorized upstream user credential during DSL execution.
 */
public record UpstreamCredentialRequest(String target, URI destination) {
	public UpstreamCredentialRequest {
		if (target == null || target.isBlank()) {
			throw new IllegalArgumentException("target is required");
		}
		if (destination == null) {
			throw new IllegalArgumentException("destination is required");
		}
		target = target.trim();
	}
}
