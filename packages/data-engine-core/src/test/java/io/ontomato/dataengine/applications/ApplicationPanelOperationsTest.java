package io.ontomato.dataengine.applications;

import static com.alibaba.fastjson2.JSONObject.of;
import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.applications.ApplicationController.CatalogueFormRequest;
import io.ontomato.dataengine.applications.ApplicationController.IdentityUpdate;
import io.ontomato.dataengine.applications.ApplicationController.PanelRegistration;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.EntryOpeningResult;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.mockito.ArgumentCaptor;
import org.springframework.http.HttpStatus;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.server.ResponseStatusException;

class ApplicationPanelOperationsTest {
    private final ApplicationCatalog catalog = mock(ApplicationCatalog.class);
    private final User user = mock(User.class);
    private final ObjectMapper json = new ObjectMapper();
    private final Map<String, Object> target = Map.of("kind", "object", "objectType", "platform:Application", "primaryKey", "app-orders");
    private final Map<String, String> entry = Map.of("path", "/applications/app-orders", "renderer", "panels");
    private MockMvc mvc;

    @BeforeEach
    void setup() {
        var identities = mock(SaTokenIdentityService.class);
        when(identities.getCurrentUser()).thenReturn(user);
        mvc = MockMvcBuilders.standaloneSetup(new ApplicationController(catalog, identities, mock(WorkbenchServiceAuthentication.class)))
            .setControllerAdvice(new ApplicationErrors()).build();
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void createsFromDraftOrSelectedTargetAndReturnsTheNewIdentityAndOpeningAccess(boolean draft) throws Exception {
        var metadata = of("names", Map.of("en", "Copy"), "descriptions", Map.of(), "icon", "app", "groups", List.of());
        var values = of("id", "app-copy", "declaration", metadata, "initialOpenEntryIds", List.of("first"),
            "entry", of("path", "/applications/app-copy", "renderer", "panels"), "panelUses", List.of());
        when(catalog.putPanelUses(eq("app-copy"), any(PanelRegistration.class), same(user), eq(true), eq(Locale.ENGLISH)))
            .thenReturn(of("openingAccess", new EntryOpeningResult(List.of("Orders"), List.of("Borrowed metric"))));

        var result = submit("save", draft ? Map.of("kind", "draft") : target, of("values", values))
            .andExpect(status().isOk()).andExpect(jsonPath("$.data.id").value("app-copy"))
            .andExpect(jsonPath("$.data.createdId").value("app-copy"))
            .andReturn();
        var message = json.readTree(result.getResponse().getContentAsString()).path("message").asText();
        assertTrue(message.contains("Orders"), message);
        assertTrue(message.contains("Borrowed metric"), message);
        verify(catalog, never()).updateIdentity(anyString(), any(), any());
    }

    @Test
    void savesLegacyIdentityAndChangesOnlyTheSubmittedField() throws Exception {
        var legacy = Map.of("kind", "object", "objectType", "platform:Application", "primaryKey", "legacy-orders");
        when(catalog.catalogueForm(any(CatalogueFormRequest.class), same(user), eq(Locale.ENGLISH)))
            .thenReturn(of("values", of("names", Map.of("en", "Orders", "fr", "Commandes"),
                "descriptions", Map.of(), "icon", "app", "allowStandalone", true)));
        submit("save", legacy, of("values", of("allowStandalone", false, "names", Map.of("en", "ignored")),
            "submittedFields", List.of("/allowStandalone"))).andExpect(status().isOk())
            .andExpect(jsonPath("$.data.id").value("legacy-orders")).andExpect(jsonPath("$.data.createdId").doesNotExist());
        verify(catalog).updateIdentity("legacy-orders",
            new IdentityUpdate(Map.of("en", "Orders", "fr", "Commandes"), Map.of(), "app", false), user);
    }

    @Test
    void patchesAnEntryRowAndPreservesTheOtherRowAndIcon() throws Exception {
        var first = use("first").fluentPut("icon", "user-cog");
        when(catalog.catalogueForm(any(CatalogueFormRequest.class), same(user), eq(Locale.ENGLISH)))
            .thenReturn(of("values", of("entry", entry, "panelUses", List.of(first, use("hidden")))));
        submit("save", target, of("values", of("panelUses", List.of(of("names", Map.of("en", "Renamed")))),
            "submittedFields", List.of("/panelUses/0/names/en"))).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("success"));
        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first"), use("hidden"))),
            "submittedFields", List.of("/panelUses"))).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("success"));
        var changes = ArgumentCaptor.forClass(PanelRegistration.class);
        verify(catalog, times(2)).putPanelUses(eq("app-orders"), changes.capture(), same(user), eq(false), eq(Locale.ENGLISH));
        assertEquals("Renamed", changes.getAllValues().getFirst().panelUses().getFirst().names().get("en"));
        for (var change : changes.getAllValues()) {
            assertEquals("user-cog", change.panelUses().getFirst().icon());
            assertEquals("hidden", change.panelUses().get(1).id());
        }
    }

    @Test
    void editsTheCompleteOwnerTableAndKeepsDefaultAgentRefusalsAtTheirRow() throws Exception {
        when(catalog.catalogueForm(any(CatalogueFormRequest.class), same(user), eq(Locale.ENGLISH)))
            .thenReturn(of("values", of("entry", entry, "panelUses", List.of(use("first"), use("hidden")))));
        submit("addEntry", target, of("entry", use("added"))).andExpect(status().isOk())
            .andExpect(jsonPath("$.kind").value("success")).andExpect(jsonPath("$.data").isEmpty());
        var added = ArgumentCaptor.forClass(PanelRegistration.class);
        verify(catalog).putPanelUses(eq("app-orders"), added.capture(), same(user), eq(false), eq(Locale.ENGLISH));
        assertEquals(List.of("first", "hidden", "added"), added.getValue().panelUses().stream().map(ApplicationPanelUse::id).toList());

        var goodAgent = of("kind", "id", "id", "disabled-agent");
        when(catalog.putPanelUses(eq("app-orders"), any(PanelRegistration.class), same(user), eq(false), eq(Locale.ENGLISH)))
            .thenThrow(new PanelResources.DefaultAgentRefusal(1, "Agent is disabled", null));
        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first"), use("hidden").fluentPut("defaultAgent", goodAgent)))))
            .andExpect(status().isConflict()).andExpect(jsonPath("$.errors[0].field").value("/panelUses/1/defaultAgent"))
            .andExpect(jsonPath("$.code").value("PAGE_DEFAULT_AGENT_UNAVAILABLE"));
        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first"), use("hidden").fluentPut("defaultAgent", "disabled-agent")))))
            .andExpect(jsonPath("$.errors[0].field").value("/panelUses/1/defaultAgent"))
            .andExpect(jsonPath("$.code").value("APPLICATION_ENTRY_INVALID"));
        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first").fluentPut("inputs", Map.of("term", 1))))))
            .andExpect(jsonPath("$.errors[0].field").value("/panelUses/0/inputs")).andExpect(jsonPath("$.errors[0].message").value("Enter an object."));
    }

    @Test
    void replacesAndRemovesOnlyTheSelectedEntry() throws Exception {
        when(catalog.catalogueForm(any(CatalogueFormRequest.class), same(user), eq(Locale.ENGLISH)))
            .thenReturn(of("values", of("entry", entry, "panelUses", List.of(use("first"), use("hidden")))));
        submit("updateEntry", target, of("entryId", "first", "entry", use("replacement")))
            .andExpect(jsonPath("$.kind").value("success"));
        submit("deleteEntry", target, of("entryId", "first")).andExpect(jsonPath("$.kind").value("success"));
        submit("deleteEntry", target, of("entryId", "missing")).andExpect(jsonPath("$.code").value("APPLICATION_ENTRY_UNAVAILABLE"));
        var changes = ArgumentCaptor.forClass(PanelRegistration.class);
        verify(catalog, times(2)).putPanelUses(eq("app-orders"), changes.capture(), same(user), eq(false), eq(Locale.ENGLISH));
        assertEquals(List.of("replacement", "hidden"), changes.getAllValues().getFirst().panelUses().stream()
            .map(ApplicationPanelUse::id).toList());
        assertEquals(List.of("hidden"), changes.getAllValues().getLast().panelUses().stream().map(ApplicationPanelUse::id).toList());
    }

    @Test
    void propagatesReferenceOwnerUnavailabilityThroughTheAuthorizedWrite() throws Exception {
        when(catalog.putPanelUses(eq("app-orders"), any(PanelRegistration.class), same(user), eq(false), eq(Locale.ENGLISH)))
            .thenThrow(new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Panel reference owner unavailable"));

        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first")))))
            .andExpect(status().isServiceUnavailable())
            .andExpect(jsonPath("$.message").value("Panel reference owner unavailable"))
            .andExpect(jsonPath("$.kind").doesNotExist());
    }

    @Test
    void namesOnlyAnEntryVisibleToTheLabelReader() throws Exception {
        when(catalog.catalogueRecord("app-orders", user, Locale.ENGLISH))
            .thenReturn(of("names", of("en", "Orders"), "panelUses", List.of(use("first"))));
        submit("deleteEntry/label", target, of("entryId", "first")).andExpect(jsonPath("$.data.label").value("Orders / first"));
        submit("deleteEntry/label", target, of("entryId", "hidden")).andExpect(jsonPath("$.data.label").value("Orders"));
        submit("addEntry/label", target, of("entry", use("added"))).andExpect(jsonPath("$.data.label").value("Orders / added"));
    }

    private ResultActions submit(String operation, Map<String, ?> selected, Object input) throws Exception {
        return mvc.perform(post(ApplicationPanelOperations.ROUTE + "/" + operation).locale(Locale.ENGLISH).contentType("application/json")
            .content(json.writeValueAsString(Map.of("target", selected, "input", input))));
    }

    private JSONObject use(String id) {
        return of("id", id, "pageKey", id, "panelId", "panel-" + id, "path", "/applications/app-orders/" + id, "names", Map.of("en", id));
    }
}
