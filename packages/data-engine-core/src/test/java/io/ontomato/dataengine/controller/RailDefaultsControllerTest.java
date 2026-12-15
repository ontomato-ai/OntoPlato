package io.ontomato.dataengine.controller;

import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import io.ontomato.dataengine.applications.ApplicationCatalog;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.RailDefaults;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

class RailDefaultsControllerTest {
    @Test
    void editingRequiresTheManagementChangeOperation() throws Exception {
        var defaults = mock(RailDefaults.class);
        var management = mock(ManagementRequestAccess.class);
        when(management.require("settings.rail-defaults.read")).thenReturn(mock(User.class));
        when(management.require("settings.rail-defaults.change")).thenThrow(new ResponseStatusException(HttpStatus.FORBIDDEN));
        var controller = new RailDefaultsController(defaults, mock(ApplicationCatalog.class), mock(AuthorizationService.class),
                management, mock(SaTokenIdentityService.class));

        MockMvcBuilders.standaloneSetup(controller).build()
                .perform(post("/platform/rail-defaults/operations/remove").contentType(MediaType.APPLICATION_JSON)
                        .content("""
                                {"target":{"kind":"object","objectType":"platform:Application","primaryKey":"dashboards"},"input":{}}
                                """))
                .andExpect(status().isForbidden());
        verifyNoInteractions(defaults);
    }
}
