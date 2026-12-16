package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.*;

import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.logging.ServiceLogContext;
import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.junit.jupiter.api.AfterEach;
import org.junit.jupiter.api.Test;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.HttpStatus;

class ApplicationRefusalsTest {
    private static final Pattern PLACEHOLDER = Pattern.compile("\\{[^}]+\\}");
    private static final List<Locale> SHIPPED_LOCALES = List.of(
            Locale.ENGLISH,
            Locale.SIMPLIFIED_CHINESE,
            Locale.TRADITIONAL_CHINESE,
            Locale.JAPANESE,
            Locale.GERMAN,
            Locale.FRENCH,
            Locale.ITALIAN,
            Locale.forLanguageTag("ar"));

    @AfterEach
    void resetLocale() {
        LocaleContextHolder.resetLocaleContext();
    }

    @Test
    void allEightLocalesCoverEveryApplicationCatalogueKeyAndPlaceholder() {
        var english = PanelOperationBundles.bundle("application_catalogue_form", Locale.ENGLISH);
        var keys = Collections.list(english.getKeys());
        assertFalse(keys.isEmpty());

        for (var locale : SHIPPED_LOCALES) {
            var bundle = PanelOperationBundles.bundle("application_catalogue_form", locale);
            for (var key : keys) {
                assertTrue(bundle.containsKey(key), locale + " missing key " + key);
                var value = bundle.getString(key);
                assertFalse(value.isBlank(), locale + " blank value for " + key);
                assertEquals(placeholders(english.getString(key)), placeholders(value),
                        locale + " placeholder mismatch for " + key);
            }
        }
    }

    @Test
    void localizedPageKeyAndPathRefusalsEmitPlatformErrorBodyWithStableCodes() {
        LocaleContextHolder.setLocale(Locale.SIMPLIFIED_CHINESE);
        var conflict = ApplicationRefusals.pageKeyConflict("main");
        assertEquals(HttpStatus.BAD_REQUEST, conflict.getStatusCode());
        assertEquals("APPLICATION_PAGE_KEY_CONFLICT", conflict.code());
        assertEquals(Map.of("pageKey", "main"), conflict.params());
        assertTrue(conflict.getReason().contains("main"));
        assertFalse(conflict.getReason().contains("Panel use page keys must be unique"));

        var advice = new BaseControllerAdvice();
        var appErrors = new ApplicationErrors();
        try (var ignored = ServiceLogContext.open(Map.of("correlationId", "corr-app-1"))) {
            var response = advice.platformRefusal(conflict);
            assertEquals(HttpStatus.BAD_REQUEST, response.getStatusCode());
            assertNotNull(response.getBody());
            assertEquals("APPLICATION_PAGE_KEY_CONFLICT", response.getBody().get("code"));
            assertEquals(conflict.getReason(), response.getBody().get("message"));
            assertEquals(Map.of("pageKey", "main"), response.getBody().get("params"));
            assertEquals("corr-app-1", response.getBody().get("correlationId"));

            var appErrorResponse = appErrors.error(conflict);
            assertEquals(HttpStatus.BAD_REQUEST, appErrorResponse.getStatusCode());
            assertInstanceOf(Map.class, appErrorResponse.getBody());
            @SuppressWarnings("unchecked")
            var body = (Map<String, Object>) appErrorResponse.getBody();
            assertEquals("APPLICATION_PAGE_KEY_CONFLICT", body.get("code"));
            assertEquals(conflict.getReason(), body.get("message"));
            assertEquals(Map.of("pageKey", "main"), body.get("params"));
            assertEquals("corr-app-1", body.get("correlationId"));
        }

        LocaleContextHolder.setLocale(Locale.ENGLISH);
        var conflictEn = ApplicationRefusals.pageKeyConflict("main");
        assertNotEquals(conflict.getReason(), conflictEn.getReason());
        assertTrue(conflictEn.getReason().contains("main"));

        var groupUnknown = ApplicationRefusals.entryGroupUnknown("orders", "missing-group");
        assertEquals("APPLICATION_ENTRY_GROUP_UNKNOWN", groupUnknown.code());
        assertEquals(Map.of("entryId", "orders", "groupKey", "missing-group"), groupUnknown.params());

        var pathOutOfSpace = ApplicationRefusals.entryPathOutOfSpace("/applications/app-1");
        assertEquals("APPLICATION_ENTRY_PATH_OUT_OF_SPACE", pathOutOfSpace.code());
        assertInstanceOf(PlatformRefusalException.class, pathOutOfSpace);
    }

    private static List<String> placeholders(String message) {
        var found = new ArrayList<String>();
        Matcher matcher = PLACEHOLDER.matcher(message);
        while (matcher.find()) {
            found.add(matcher.group());
        }
        Collections.sort(found);
        return found;
    }
}
