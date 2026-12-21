package io.ontomato.dataengine.service.sys.impl;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.Base64;
import java.util.UUID;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.core.utils.AuthCrypto;
import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ResponseStatusException;

@Component
public class LoginChallenge {
    public record Envelope(String wrappedKey, String iv, String contents) {}
    public record Credentials(String challenge, String loginCode, String password, String domainId, String newPassword) {}

    private final JdbcTemplate jdbc;
    private final ObjectMapper json;
    private final AuthCrypto crypto;
    private final SecretKeySpec signingKey;
    private final boolean enabled;

    public LoginChallenge(JdbcTemplate jdbc, ObjectMapper json, AuthCrypto crypto,
            @Value("${sa-token.jwt-secret-key}") String secret,
            @Value("${ONTOMATO_LOGIN_CHALLENGE_ENABLED:false}") boolean enabled) {
        this.jdbc = jdbc;
        this.json = json;
        this.crypto = crypto;
        this.signingKey = new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256");
        this.enabled = enabled;
    }

    public boolean enabled() {
        return enabled;
    }

    public String issue() {
        String payload = Instant.now().plusSeconds(60).getEpochSecond() + "." + UUID.randomUUID();
        return payload + "." + Base64.getUrlEncoder().withoutPadding().encodeToString(signature(payload));
    }

    public Credentials consume(Envelope encrypted) {
        if (encrypted == null || encrypted.wrappedKey() == null || encrypted.iv() == null || encrypted.contents() == null) {
            throw invalidChallenge();
        }
        Credentials parsed;
        try {
            parsed = json.readValue(crypto.openLoginEnvelope(encrypted.wrappedKey(), encrypted.iv(), encrypted.contents()),
                    Credentials.class);
        } catch (IOException invalid) {
            throw invalidChallenge();
        }
        if (parsed == null || parsed.challenge() == null || parsed.challenge().length() > 110
                || parsed.loginCode() == null || parsed.password() == null) throw invalidChallenge();

        String[] parts = parsed.challenge().split("\\.", -1);
        UUID id;
        try {
            if (parts.length != 3 || !MessageDigest.isEqual(signature(parts[0] + "." + parts[1]),
                    Base64.getUrlDecoder().decode(parts[2]))) throw invalidChallenge();
            long expiry = Long.parseLong(parts[0]);
            if (expiry <= Instant.now().getEpochSecond()) throw invalidChallenge();
            id = UUID.fromString(parts[1]);
        } catch (IllegalArgumentException invalid) {
            throw invalidChallenge();
        }
        if (jdbc.update("""
                INSERT INTO sys_consumed_login_challenge (id, expires_at)
                VALUES (?, now() + interval '5 minutes') ON CONFLICT DO NOTHING
                """, id) != 1) throw invalidChallenge();
        return parsed;
    }

    @Scheduled(initialDelay = 60_000, fixedDelay = 60_000)
    void expire() {
        if (!enabled) return;
        jdbc.update("""
                DELETE FROM sys_consumed_login_challenge c USING (
                  SELECT id FROM sys_consumed_login_challenge WHERE expires_at <= now()
                  ORDER BY expires_at LIMIT 1000 FOR UPDATE SKIP LOCKED
                ) expired WHERE c.id = expired.id
                """);
    }

    private byte[] signature(String payload) {
        try {
            Mac mac = Mac.getInstance(signingKey.getAlgorithm());
            mac.init(signingKey);
            return mac.doFinal(("ontoplato:login-challenge:" + payload).getBytes(StandardCharsets.UTF_8));
        } catch (GeneralSecurityException unavailable) {
            throw new IllegalStateException("Login challenge signing unavailable", unavailable);
        }
    }

    private static ResponseStatusException invalidChallenge() {
        return new ResponseStatusException(HttpStatus.UNAUTHORIZED,
                GovernanceRefusals.currentCopy().get("auth.error.invalidCredentials"));
    }
}
