package io.ontomato.dataengine.service;

/** The platform panel and projection ID namespace defined by the product record contract. */
public final class BuiltinProductIds {
    public static final String PREFIX = "builtin-product-";
    public static final String PLATFORM_CONVERSATION_PANEL_ID = PREFIX + "agents-conversation";
    private static final int MAX_LENGTH = 200;

    private BuiltinProductIds() {}

    public static boolean isReserved(String id) {
        return id != null && id.startsWith(PREFIX);
    }

    public static boolean isValid(String id) {
        return isReserved(id) && id.length() > PREFIX.length() && id.length() <= MAX_LENGTH;
    }
}
