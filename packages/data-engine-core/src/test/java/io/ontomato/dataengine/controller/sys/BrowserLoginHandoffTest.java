package io.ontomato.dataengine.controller.sys;

import java.net.URI;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;

class BrowserLoginHandoffTest {
    @Test
    void restrictsReturnTargetsToThePlatformMount() {
        assertEquals(URI.create("/workspace/#/chat"), BrowserLoginHandoff.siteTarget("/workspace/#/chat", "/workspace"));
        assertThrows(IllegalArgumentException.class,
                () -> BrowserLoginHandoff.siteTarget("https://example.invalid/", "/workspace"));
        assertThrows(IllegalArgumentException.class,
                () -> BrowserLoginHandoff.siteTarget("/workspace-other/", "/workspace"));
        assertThrows(IllegalArgumentException.class,
                () -> BrowserLoginHandoff.siteTarget("/workspace/../other", "/workspace"));
    }
}
