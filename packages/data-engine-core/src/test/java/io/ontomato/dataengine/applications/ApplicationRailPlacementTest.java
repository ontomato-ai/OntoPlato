package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class ApplicationRailPlacementTest {
    @Test
    void onlyThePlatformsOwnApplicationsKeepTheirDeclaredRailPlace() {
        assertEquals("builders", ApplicationCatalog.railPlacement("native", "builders"));
        assertEquals("top", ApplicationCatalog.railPlacement("native", "top"));
        for (String kind : new String[] {"product", "connected", "link", "hosted"})
            assertEquals("shortcuts", ApplicationCatalog.railPlacement(kind, "apps"));
    }
}
