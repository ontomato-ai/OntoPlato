package io.ontomato.dataengine.service;

import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.LabelSource;
import java.util.Locale;
import java.util.ResourceBundle;

public final class ModelSettingsPanelCopy {
    public static final String USAGE_TITLE = "panels.modelSettings.usageTitle";
    public static final LabelSource USAGE_TITLE_SOURCE = new LabelSource("model_settings_panel", USAGE_TITLE);

    private ModelSettingsPanelCopy() {}

    public static String usageTitle(Locale locale) {
        return ResourceBundle.getBundle("model_settings_panel", locale,
                ResourceBundle.Control.getNoFallbackControl(ResourceBundle.Control.FORMAT_PROPERTIES))
                .getString(USAGE_TITLE);
    }
}
