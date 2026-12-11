package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import org.junit.jupiter.api.Test;

class ApplicationIconCatalogTest {
    @Test
    void loadsApplicationIconsFromThePackagedCatalog() throws Exception {
        var catalog = new ApplicationIconCatalog(new ObjectMapper());
        assertTrue(catalog.contains("users"));
        assertFalse(catalog.contains("https://example.com/icon.svg"));
    }
}
