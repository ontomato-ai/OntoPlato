package io.ontomato.dataengine.paneloperations;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import java.util.Locale;

/** Canonical shared form and owner error copy exported once across all panel operations. */
public final class PanelOperationCommonCopy {
    public static final String BUNDLE = "panel_operation_common";
    public static final String PREFIX = "panels.common.";
    public static final LabelSource LABEL_SOURCE = new LabelSource(BUNDLE, PREFIX);
    public static final String DRAFT_ID_PRESENT = PREFIX + "draftIdPresent";
    public static final String TARGET_ID_MISMATCH = PREFIX + "targetIdMismatch";
    public static final String TARGET_READ_FAILED = PREFIX + "targetReadFailed";
    public static final String SAVE_FAILED = PREFIX + "saveFailed";
    public static final String DELETE_FAILED = PREFIX + "deleteFailed";

    private PanelOperationCommonCopy() {}

    public static String text(Locale locale, String key) {
        return PanelOperationBundles.text(BUNDLE, locale, key);
    }

    public static String saveFailed(Locale locale) {
        return text(locale, SAVE_FAILED);
    }

    public static String idMismatchMessage(boolean draft, Locale locale) {
        return text(locale, draft ? DRAFT_ID_PRESENT : TARGET_ID_MISMATCH);
    }

    public static JSONObject idMismatchRefusal(boolean draft, Locale locale) {
        return JSONObject.of("kind", "refusal", "code", "TARGET_ID_MISMATCH", "message", idMismatchMessage(draft, locale));
    }
}
