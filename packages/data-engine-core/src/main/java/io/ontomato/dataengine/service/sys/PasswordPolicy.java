package io.ontomato.dataengine.service.sys;

import java.text.Normalizer;
import java.util.Locale;
import java.util.Set;

import io.ontomato.dataengine.service.sys.panel.GovernanceRefusals;

public final class PasswordPolicy {
    public static final String TEMPORARY_PREFIX = "temporary:";
    private static final Set<String> COMMON = Set.of("password", "password1", "password123", "admin123",
            "welcome1", "letmein", "iloveyou", "qwerty", "qwerty123", "abc123", "changeme");

    private PasswordPolicy() {}

    public static void requireValid(String password, String loginCode) {
        if (!isValid(password, loginCode)) {
            throw GovernanceRefusals.of("USER_PASSWORD_WEAK", "user.error.passwordWeak");
        }
    }

    public static boolean isValid(String password, String loginCode) {
        if (password == null || password.isBlank() || password.codePointCount(0, password.length()) < 8) return false;
        String normalized = fold(password);
        if (loginCode != null && !loginCode.isBlank() && normalized.contains(fold(loginCode))) return false;
        if (COMMON.contains(normalized.replaceAll("[^a-z0-9]", ""))) return false;

        int categories = 0;
        for (int offset = 0; offset < password.length();) {
            int cp = password.codePointAt(offset);
            if (Character.isISOControl(cp)) return false;
            if (Character.isUpperCase(cp)) categories |= 1;
            else if (Character.isLowerCase(cp)) categories |= 2;
            else if (Character.isDigit(cp)) categories |= 4;
            else if (!Character.isLetter(cp) && !Character.isWhitespace(cp)) categories |= 8;
            offset += Character.charCount(cp);
        }
        return Integer.bitCount(categories) >= 3;
    }

    private static String fold(String value) {
        return Normalizer.normalize(value, Normalizer.Form.NFKC).toLowerCase(Locale.ROOT);
    }
}
