package io.ontomato.dataengine.applications;

import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import java.util.Locale;
import java.util.Map;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;

/**
 * Single definition point for localized Tier-2 application catalogue and publication refusals.
 * Every refusal carries a stable upper-case reason code, optional parameters, and a message
 * resolved in the active request locale from {@code application_catalogue_form}.
 */
public final class ApplicationRefusals {
    private static final String BUNDLE = "application_catalogue_form";

    private ApplicationRefusals() {}

    static String format(Locale locale, String key, Map<String, ?> params) {
        var text = PanelOperationBundles.text(BUNDLE, locale, key);
        if (params != null) {
            for (var entry : params.entrySet()) {
                text = text.replace("{" + entry.getKey() + "}", String.valueOf(entry.getValue()));
            }
        }
        return text;
    }

    private static PlatformRefusalException refusal(HttpStatus status, String code, String key, Map<String, Object> params) {
        return new PlatformRefusalException(status, code, format(LocaleContextHolder.getLocale(), key, params), params);
    }

    public static PlatformRefusalException pageKeyConflict(String pageKey) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_PAGE_KEY_CONFLICT",
                "error.pageKeyConflict", Map.of("pageKey", pageKey));
    }

    public static PlatformRefusalException pageKeyReserved(String pageKey) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_PAGE_KEY_RESERVED",
                "error.pageKeyReserved", Map.of("pageKey", pageKey));
    }

    public static String pageKeyReservedMessage(Locale locale, String pageKey) {
        return format(locale, "error.pageKeyReserved", Map.of("pageKey", pageKey));
    }

    public static PlatformRefusalException entryPathConflict(String path) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_ENTRY_PATH_CONFLICT",
                "error.entryPathConflict", Map.of("path", path));
    }

    public static PlatformRefusalException entryPathOutOfSpace(String root) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_ENTRY_PATH_OUT_OF_SPACE",
                "error.entryPathOutOfSpace", Map.of("root", root));
    }

    public static PlatformRefusalException entryPathReserved(String path) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_ENTRY_PATH_RESERVED",
                "error.entryPathReserved", Map.of("path", path));
    }

    public static PlatformRefusalException entryPathInvalid(String path) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_ENTRY_PATH_INVALID",
                "error.entryPathInvalid", Map.of("path", path == null ? "" : path));
    }

    public static PlatformRefusalException entryGroupUnknown(String entryId, String groupKey) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_ENTRY_GROUP_UNKNOWN",
                "error.entryGroupUnknown", Map.of("entryId", entryId, "groupKey", groupKey));
    }

    public static PlatformRefusalException entryIdDuplicate(String entryId) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_ENTRY_ID_DUPLICATE",
                "error.entryIdDuplicate", Map.of("entryId", entryId));
    }

    public static PlatformRefusalException pageKeyDuplicate(String pageKey) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_PAGE_KEY_DUPLICATE",
                "error.pageKeyDuplicate", Map.of("pageKey", pageKey));
    }

    public static PlatformRefusalException entryPathDuplicate(String path) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_ENTRY_PATH_DUPLICATE",
                "error.entryPathDuplicate", Map.of("path", path));
    }

    public static PlatformRefusalException entryInvalid() {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_ENTRY_INVALID",
                "error.entryInvalid", Map.of());
    }

    public static PlatformRefusalException entryNamesRequired(String entryId) {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_ENTRY_NAMES_REQUIRED",
                "error.entryNamesRequired", Map.of("entryId", entryId));
    }

    public static PlatformRefusalException declarationInvalid() {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_DECLARATION_INVALID",
                "error.declarationInvalid", Map.of());
    }

    public static PlatformRefusalException groupInvalid() {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_GROUP_INVALID",
                "error.groupInvalid", Map.of());
    }

    public static PlatformRefusalException initialOpenEntriesInvalid() {
        return refusal(HttpStatus.BAD_REQUEST, "APPLICATION_INITIAL_OPEN_ENTRIES_INVALID",
                "error.initialOpenEntriesInvalid", Map.of());
    }

    public static PlatformRefusalException alreadyExists(String applicationId) {
        return refusal(HttpStatus.CONFLICT, "APPLICATION_ALREADY_EXISTS",
                "error.alreadyExists", Map.of("applicationId", applicationId));
    }

    public static PlatformRefusalException registrationChanged() {
        return refusal(HttpStatus.CONFLICT, "APPLICATION_REGISTRATION_CONFLICT",
                "error.registrationChanged", Map.of());
    }

    public static PlatformRefusalException builtinCopyNotAllowed(Locale locale) {
        return new PlatformRefusalException(HttpStatus.BAD_REQUEST, "APPLICATION_BUILTIN_COPY_FORBIDDEN",
                format(locale, "error.builtinCopyNotAllowed", Map.of()));
    }

    public static PlatformRefusalException forbidden() {
        return forbidden(Map.of());
    }

    static PlatformRefusalException forbidden(Map<String, Object> params) {
        return refusal(HttpStatus.FORBIDDEN, "APPLICATION_FORBIDDEN", "error.forbidden", params);
    }
}
