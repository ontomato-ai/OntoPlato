package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.applications.ApplicationController;
import io.ontomato.dataengine.controller.EntryDependencyController;

public class PlatformApplicationController {
    public static final String[] SERVICE_PATHS = {
        ApplicationController.PANEL_USES_BY_PANEL,
        EntryDependencyController.AFFECTED_ROOTS, EntryDependencyController.DEPENDENCIES, EntryDependencyController.EVENTS
    };
    private PlatformApplicationController() {}
}
