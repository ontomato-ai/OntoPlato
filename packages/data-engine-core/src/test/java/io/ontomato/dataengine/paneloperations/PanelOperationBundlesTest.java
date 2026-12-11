package io.ontomato.dataengine.paneloperations;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;

class PanelOperationBundlesTest {
    private static final Set<String> COMMON_KEYS = Set.of(
            PanelOperationCommonCopy.DRAFT_ID_PRESENT,
            PanelOperationCommonCopy.TARGET_ID_MISMATCH,
            PanelOperationCommonCopy.TARGET_READ_FAILED,
            PanelOperationCommonCopy.SAVE_FAILED,
            PanelOperationCommonCopy.DELETE_FAILED);

    @Test
    void normalizesLocaleObjectsAcrossSupportedRegionalAndChineseVariants() {
        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale((Locale) null));
        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale(Locale.ROOT));
        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale(Locale.forLanguageTag("ko-KR")));

        for (String tag : PanelOperationBundles.SUPPORTED_TAGS) {
            Locale expected = Locale.forLanguageTag(tag);
            assertEquals(expected, PanelOperationBundles.normalizeLocale(expected), tag);
        }

        for (String traditional : Set.of("zh-TW", "zh-HK", "zh-MO", "zh-Hant", "zh-Hant-TW", "zh-Hant-HK")) {
            assertEquals(Locale.TAIWAN, PanelOperationBundles.normalizeLocale(Locale.forLanguageTag(traditional)), traditional);
        }
        for (String simplified : Set.of("zh", "zh-CN", "zh-SG", "zh-Hans", "zh-Hans-CN")) {
            assertEquals(Locale.SIMPLIFIED_CHINESE, PanelOperationBundles.normalizeLocale(Locale.forLanguageTag(simplified)), simplified);
        }

        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale(Locale.US));
        assertEquals(Locale.FRENCH, PanelOperationBundles.normalizeLocale(Locale.CANADA_FRENCH));
        assertEquals(Locale.GERMAN, PanelOperationBundles.normalizeLocale(Locale.forLanguageTag("de-AT")));
        assertEquals(Locale.JAPANESE, PanelOperationBundles.normalizeLocale(Locale.JAPAN));
        assertEquals(Locale.ITALIAN, PanelOperationBundles.normalizeLocale(Locale.forLanguageTag("it-CH")));
        assertEquals(Locale.forLanguageTag("ar"), PanelOperationBundles.normalizeLocale(Locale.forLanguageTag("ar-SA")));
    }

    @Test
    void normalizesLanguageTagsAndAcceptLanguageHeaders() {
        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale((String) null));
        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale(""));
        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale("   "));

        assertEquals(Locale.SIMPLIFIED_CHINESE, PanelOperationBundles.normalizeLocale("zh_CN"));
        assertEquals(Locale.TAIWAN, PanelOperationBundles.normalizeLocale("zh_TW"));
        assertEquals(Locale.TAIWAN, PanelOperationBundles.normalizeLocale("zh_HK"));
        assertEquals(Locale.TAIWAN, PanelOperationBundles.normalizeLocale("zh_MO"));
        assertEquals(Locale.TAIWAN, PanelOperationBundles.normalizeLocale("zh-Hant"));
        assertEquals(Locale.FRENCH, PanelOperationBundles.normalizeLocale("fr_CA"));

        assertEquals(Locale.SIMPLIFIED_CHINESE, PanelOperationBundles.normalizeLocale("zh-CN,zh;q=0.9,en;q=0.8"));
        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale("zz;q=1, fr;q=0"));
        assertEquals(Locale.FRENCH, PanelOperationBundles.normalizeLocale("zz, fr;q=0.9"));
        assertEquals(Locale.GERMAN, PanelOperationBundles.normalizeLocale("ko;q=0.9, de-AT;q=0.8, en;q=0.5"));
        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale("ko;q=0.9, *;q=0.5"));
        assertEquals(Locale.JAPANESE, PanelOperationBundles.normalizeLocale("fr-CA;q=0.7, ja-JP;q=0.9"));
        assertEquals(Locale.ENGLISH, PanelOperationBundles.normalizeLocale("invalid;;header"));
    }

    @Test
    void commonErrorBundleHasExactEightLocaleParityAndUtf8Encoding() throws IOException {
        var english = PanelOperationBundles.exactLocaleBundle(PanelOperationCommonCopy.BUNDLE, "en");
        assertEquals(COMMON_KEYS, english.keySet());

        for (String tag : PanelOperationBundles.SUPPORTED_TAGS) {
            var exact = PanelOperationBundles.exactLocaleBundle(PanelOperationCommonCopy.BUNDLE, tag);
            assertEquals(COMMON_KEYS, exact.keySet(), tag);
            Locale locale = Locale.forLanguageTag(tag);
            for (String key : COMMON_KEYS) {
                String value = exact.getString(key);
                assertNotNull(value, tag + ":" + key);
                assertFalse(value.isBlank(), tag + ":" + key);
                assertEquals(value, PanelOperationCommonCopy.text(locale, key), tag + ":" + key);
                if (!"en".equals(tag)) {
                    assertNotEquals(english.getString(key), value, tag + ":" + key);
                }
            }
        }

        assertTrue(PanelOperationCommonCopy.saveFailed(Locale.SIMPLIFIED_CHINESE).contains("属主"));
        assertTrue(PanelOperationCommonCopy.saveFailed(Locale.TAIWAN).contains("屬主"));
        assertTrue(PanelOperationCommonCopy.saveFailed(Locale.JAPANESE).contains("オーナー"));

        var draftRefusal = PanelOperationCommonCopy.idMismatchRefusal(true, Locale.forLanguageTag("zh-HK"));
        assertEquals("refusal", draftRefusal.getString("kind"));
        assertEquals("TARGET_ID_MISMATCH", draftRefusal.getString("code"));
        assertEquals(PanelOperationCommonCopy.idMismatchMessage(true, Locale.TAIWAN), draftRefusal.getString("message"));

        var existingRefusal = PanelOperationCommonCopy.idMismatchRefusal(false, Locale.ENGLISH);
        assertEquals("refusal", existingRefusal.getString("kind"));
        assertEquals("TARGET_ID_MISMATCH", existingRefusal.getString("code"));
        assertEquals("The values name another object", existingRefusal.getString("message"));

        assertThrows(IOException.class, () -> PanelOperationBundles.exactLocaleBundle("missing_bundle", "en"));
    }

    @Test
    void catalogExportsCommonKeysForAllLocalesAndNoFormErrorKeys() throws IOException {
        var catalog = PanelOperationCatalog.assemble(PanelOperationOwners.declarations());
        assertEquals(Set.copyOf(PanelOperationBundles.SUPPORTED_TAGS), catalog.locales().keySet());

        for (String tag : PanelOperationBundles.SUPPORTED_TAGS) {
            Map<String, String> messages = catalog.locales().get(tag);
            Locale locale = Locale.forLanguageTag(tag);
            for (String key : COMMON_KEYS) {
                assertEquals(PanelOperationCommonCopy.text(locale, key), messages.get(key), tag + ":" + key);
            }
        }

        for (Map<String, Object> operation : catalog.operations()) {
            String id = String.valueOf(operation.get("id"));
            assertFalse(operation.containsKey("formErrorKeys"), "Unexpected formErrorKeys on " + id);
            assertFailureKeyPresent(id, operation.get("request"), catalog.locales());
            assertFailureKeyPresent(id, operation.get("record"), catalog.locales());
            assertFailureKeyPresent(id, operation.get("impact"), catalog.locales());
        }
    }

    private static void assertFailureKeyPresent(String id, Object section, Map<String, Map<String, String>> locales) {
        if (!(section instanceof Map<?, ?> map)) {
            return;
        }
        Object failureKey = map.get("failureKey");
        if (!(failureKey instanceof String key)) {
            return;
        }
        for (String tag : PanelOperationBundles.SUPPORTED_TAGS) {
            String text = locales.get(tag).get(key);
            assertTrue(text != null && !text.isBlank(), "Missing failureKey " + key + " for " + id + " in " + tag);
        }
    }
}
