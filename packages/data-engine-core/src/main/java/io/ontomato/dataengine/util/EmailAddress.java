package io.ontomato.dataengine.util;

import java.util.regex.Pattern;

/** The platform's one rule for what an email address looks like: some text, an @, and a dotted domain, no spaces. */
public final class EmailAddress {
    private static final Pattern PATTERN = Pattern.compile("^[^\\s@]+@[^\\s@]+\\.[^\\s@]+$");

    private EmailAddress() {
    }

    public static boolean isValid(String text) {
        return PATTERN.matcher(text).matches();
    }
}
