package io.ontomato.dataengine.service;

import io.ontomato.dataengine.paneloperations.PanelOperationBundles;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import java.util.Locale;

public final class ModelSettingsPanelCopy {
    public static final String USAGE_TITLE = "panels.modelSettings.usageTitle";
    public static final LabelSource USAGE_TITLE_SOURCE = new LabelSource("model_settings_panel", USAGE_TITLE);

    private ModelSettingsPanelCopy() {}

    public static String usageTitle(Locale locale) {
        return PanelOperationBundles.text("model_settings_panel", locale, USAGE_TITLE);
    }
}
