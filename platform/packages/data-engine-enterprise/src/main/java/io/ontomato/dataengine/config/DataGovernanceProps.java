package io.ontomato.dataengine.config;

import org.springframework.boot.context.properties.ConfigurationProperties;

import lombok.Getter;
import lombok.Setter;

/**
 * External data governance platform and its SSO ticket client, moved here from the workbench server.
 * The URL and the secret have no default: when either is missing no jump address is issued and nothing
 * falls back to another platform. The environment names stay DATA_GOVERNANCE_URL, SSO_CLIENT_ID,
 * SSO_CLIENT_SECRET and SSO_PROVIDER, because the external platform owns the client credentials.
 * Deliberately no toString, so the secret never reaches a log line or a configuration dump.
 */
@Getter
@Setter
@ConfigurationProperties(prefix = "ontomato.data-governance")
public class DataGovernanceProps {

    /** Base URL of the external platform; empty means not integrated. */
    private String url = "";

    private final Sso sso = new Sso();

    @Getter
    @Setter
    public static class Sso {

        private String clientId = "wenshu";

        private String clientSecret = "";

        private String provider = "wenshu";
    }
}
