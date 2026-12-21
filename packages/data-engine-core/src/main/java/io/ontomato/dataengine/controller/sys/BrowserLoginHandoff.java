package io.ontomato.dataengine.controller.sys;

import java.net.URI;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Locale;

import org.springframework.http.ResponseCookie;

/** Browser-facing return path and cookie for a single login handoff. */
public final class BrowserLoginHandoff {
    static final String COOKIE = "ontomato_login_handoff";

    private BrowserLoginHandoff() {}

    public static URI siteTarget(String path, String basePath) {
        if (path == null || path.length() > 2048 || !path.startsWith("/") || path.startsWith("//")
                || path.indexOf('\\') >= 0 || path.chars().anyMatch(Character::isISOControl)) {
            throw new IllegalArgumentException("Invalid sign-in return path");
        }
        URI uri = URI.create(path);
        String raw = uri.getRawPath();
        String lower = raw.toLowerCase(Locale.ROOT);
        if (uri.getRawAuthority() != null || lower.contains("%2f") || lower.contains("%5c")
                || lower.contains("%2e") || lower.contains("%25") || !uri.normalize().getRawPath().equals(raw)
                || !(basePath.isEmpty() || raw.equals(basePath) || raw.startsWith(basePath + "/"))) {
            throw new IllegalArgumentException("Invalid sign-in return path");
        }
        return uri;
    }

    public static URI callback(String basePath, URI target) {
        return URI.create(basePath + "/#/auth/callback" + redirectQuery(target));
    }

    public static String redirectQuery(URI target) {
        return target == null ? "" : "?redirect=" + URLEncoder.encode(target.toString(), StandardCharsets.UTF_8);
    }

    public static ResponseCookie cookie(String basePath, String value, boolean secure, int seconds) {
        return ResponseCookie.from(COOKIE, value).path(basePath + "/api/data-query/sso/verifyTicket")
                .httpOnly(true).secure(secure).sameSite("Lax").maxAge(Duration.ofSeconds(seconds)).build();
    }
}
