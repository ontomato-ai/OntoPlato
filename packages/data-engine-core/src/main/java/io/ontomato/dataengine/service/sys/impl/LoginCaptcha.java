package io.ontomato.dataengine.service.sys.impl;

import java.awt.Color;
import java.awt.Font;
import java.awt.RenderingHints;
import java.awt.image.BufferedImage;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.security.GeneralSecurityException;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Base64;
import java.util.HexFormat;
import java.util.Locale;
import java.util.UUID;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import javax.imageio.ImageIO;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.scheduling.annotation.Scheduled;
import org.springframework.stereotype.Component;

@Component
public class LoginCaptcha {
    public record Challenge(String id, String image) {}
    private static final String CHARACTERS = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ";
    private final JdbcTemplate jdbc;
    private final SecretKeySpec key;
    private final boolean enabled;
    private final SecureRandom random = new SecureRandom();

    public LoginCaptcha(JdbcTemplate jdbc, @Value("${sa-token.jwt-secret-key}") String secret,
            @Value("${ONTOMATO_LOGIN_CAPTCHA_ENABLED:false}") boolean enabled) {
        this.jdbc = jdbc;
        this.key = new SecretKeySpec(secret.getBytes(StandardCharsets.UTF_8), "HmacSHA256");
        this.enabled = enabled;
    }

    public boolean enabled() { return enabled; }

    public Challenge issue(String address, String account) {
        UUID id = UUID.randomUUID();
        StringBuilder answer = new StringBuilder(6);
        for (int i = 0; i < 6; i++) answer.append(CHARACTERS.charAt(random.nextInt(CHARACTERS.length())));
        String solution = answer.toString();
        String image = render(solution);
        jdbc.update("""
                INSERT INTO sys_login_captcha (id, subject, answer_digest, expires_at)
                VALUES (?, ?, ?, now() + interval '2 minutes')
                """, id, subject(address, account), digest("answer:" + id + ":" + solution));
        return new Challenge(id.toString(), image);
    }

    public boolean consume(String address, String account, String id, String answer) {
        if (id == null || id.length() != 36 || answer == null || !answer.matches("[A-Za-z0-9]{6}")) return false;
        UUID uuid;
        try {
            uuid = UUID.fromString(id);
        } catch (IllegalArgumentException ignored) {
            return false;
        }
        var expected = jdbc.queryForList("""
                DELETE FROM sys_login_captcha
                WHERE id = ? AND subject = ? AND expires_at > now() RETURNING answer_digest
                """, String.class, uuid, subject(address, account));
        return !expected.isEmpty() && MessageDigest.isEqual(
                expected.getFirst().getBytes(StandardCharsets.US_ASCII),
                digest("answer:" + uuid + ":" + answer.toUpperCase(Locale.ROOT)).getBytes(StandardCharsets.US_ASCII));
    }

    @Scheduled(initialDelay = 60_000, fixedDelay = 60_000)
    void purge() {
        if (!enabled) return;
        jdbc.update("""
                DELETE FROM sys_login_captcha WHERE id IN (
                    SELECT id FROM sys_login_captcha WHERE expires_at <= now()
                    ORDER BY expires_at LIMIT 1000 FOR UPDATE SKIP LOCKED)
                """);
    }

    private String subject(String address, String account) {
        return digest("subject:" + address.length() + ":" + address + account);
    }

    private String digest(String input) {
        try {
            Mac mac = Mac.getInstance(key.getAlgorithm());
            mac.init(key);
            return HexFormat.of().formatHex(mac.doFinal(("ontoplato:login-captcha:" + input).getBytes(StandardCharsets.UTF_8)));
        } catch (GeneralSecurityException unavailable) {
            throw new IllegalStateException("Login verification signing unavailable", unavailable);
        }
    }

    private String render(String answer) {
        var image = new BufferedImage(166, 48, BufferedImage.TYPE_INT_RGB);
        var drawing = image.createGraphics();
        try {
            drawing.setColor(new Color(248, 249, 252));
            drawing.fillRect(0, 0, image.getWidth(), image.getHeight());
            drawing.setRenderingHint(RenderingHints.KEY_ANTIALIASING, RenderingHints.VALUE_ANTIALIAS_ON);
            for (int i = 0; i < 18; i++) {
                drawing.setColor(new Color(170 + random.nextInt(60), 170 + random.nextInt(60), 170 + random.nextInt(60)));
                int x = random.nextInt(image.getWidth()), y = random.nextInt(image.getHeight());
                drawing.drawLine(x, y, x + random.nextInt(31) - 15, y + random.nextInt(15) - 7);
            }
            drawing.setFont(new Font(Font.SANS_SERIF, Font.BOLD, 28));
            for (int i = 0; i < answer.length(); i++) {
                var transform = drawing.getTransform();
                int x = 9 + i * 26, y = 30 + random.nextInt(8);
                drawing.rotate((random.nextDouble() - 0.5) * 0.5, x, y);
                drawing.setColor(new Color(20 + random.nextInt(55), 20 + random.nextInt(55), 20 + random.nextInt(55)));
                drawing.drawString(answer.substring(i, i + 1), x, y);
                drawing.setTransform(transform);
            }
        } finally {
            drawing.dispose();
        }
        try {
            var bytes = new ByteArrayOutputStream();
            if (!ImageIO.write(image, "png", bytes)) throw new IOException("PNG writer unavailable");
            return "data:image/png;base64," + Base64.getEncoder().encodeToString(bytes.toByteArray());
        } catch (IOException failure) {
            throw new IllegalStateException("Could not render login verification", failure);
        }
    }
}
