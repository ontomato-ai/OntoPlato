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
import io.ontomato.dataengine.config.PlatformRefusalException;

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
        mvc = MockMvcBuilders.standaloneSetup(new ApplicationController(catalog, identities, new WorkbenchServiceAuthentication("test-service"), null, null))
            .setControllerAdvice(new ApplicationErrors()).build();
        when(catalog.preparePanelSource(anyString(), any(), same(user), anyBoolean()))
            .thenReturn(of("references", of("domainId", "domain")));
    }

    @ParameterizedTest
    @ValueSource(booleans = {false, true})
    void createsFromDraftOrSelectedTargetAndReturnsTheNewIdentityAndOpeningAccess(boolean draft) throws Exception {
        var metadata = of("names", Map.of("en", "Copy"), "descriptions", Map.of(), "icon", "app", "groups", List.of());
        var values = of("id", "app-copy", "declaration", metadata, "initialOpenEntryIds", List.of("first"),
            "entry", of("path", "/applications/app-copy", "renderer", "panels"), "panelUses", List.of());
        when(catalog.publishValidatedPanelSource(eq("app-copy"), any(PanelRegistration.class), same(user), eq(true), any()))
            .thenReturn(of("openingAccess", new EntryOpeningResult(List.of("Orders"), List.of("Borrowed metric"))));

        var preparation = submit("save", draft ? Map.of("kind", "draft") : target, of("values", values))
            .andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("needsValidation"))
            .andExpect(jsonPath("$.applicationId").value("app-copy"))
            .andExpect(jsonPath("$.createOnly").value(true))
            .andExpect(jsonPath("$.registration.declaration.names.en").value("Copy"))
            .andExpect(jsonPath("$.registration.declaration.panelUses").doesNotHaveJsonPath())
            .andReturn();
        verify(catalog, never()).publishValidatedPanelSource(anyString(), any(), any(), anyBoolean(), any());
        var prepared = json.readTree(preparation.getResponse().getContentAsString());
        var result = mvc.perform(post("/internal" + ApplicationPanelOperations.ROUTE + "/save/commit")
                .header(WorkbenchServiceAuthentication.HEADER, "test-service").locale(Locale.ENGLISH).contentType("application/json")
                .content(json.writeValueAsString(Map.of("applicationId", "app-copy", "createOnly", true,
                    "registration", prepared.get("registration"), "validation",
                    Map.of("references", prepared.get("references"), "candidates", List.of())))))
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
            .andExpect(jsonPath("$.receipt.data.id").value("legacy-orders")).andExpect(jsonPath("$.receipt.data.createdId").doesNotExist());
        verify(catalog).updateIdentity("legacy-orders",
            new IdentityUpdate(Map.of("en", "Orders", "fr", "Commandes"), Map.of(), "app", false), user);
    }

    @Test
    void patchesAnEntryRowAndPreservesTheOtherRowAndIcon() throws Exception {
        var first = use("first").fluentPut("icon", "user-cog");
        when(catalog.catalogueForm(any(CatalogueFormRequest.class), same(user), eq(Locale.ENGLISH)))
            .thenReturn(of("values", of("entry", entry, "panelUses", List.of(first, use("hidden")))));
        submit("save", target, of("values", of("panelUses", List.of(of("names", Map.of("en", "Renamed")))),
            "submittedFields", List.of("/panelUses/0/names/en"))).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("needsValidation"));
        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first"), use("hidden"))),
            "submittedFields", List.of("/panelUses"))).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("needsValidation"));
        var changes = ArgumentCaptor.forClass(PanelRegistration.class);
        verify(catalog, times(2)).preparePanelSource(eq("app-orders"), changes.capture(), same(user), eq(false));
        assertEquals("Renamed", changes.getAllValues().getFirst().panelUses().getFirst().names().get("en"));
        for (var change : changes.getAllValues()) {
            assertEquals("user-cog", change.panelUses().getFirst().icon());
            assertEquals("hidden", change.panelUses().get(1).id());
        }
    }

    @Test
    void preparesTheCompleteOwnerTableAndReportsMalformedDefaultsAtTheirRow() throws Exception {
        when(catalog.catalogueForm(any(CatalogueFormRequest.class), same(user), eq(Locale.ENGLISH)))
            .thenReturn(of("values", of("entry", entry, "panelUses", List.of(use("first"), use("hidden")))));
        submit("addEntry", target, of("entry", use("added"))).andExpect(status().isOk())
            .andExpect(jsonPath("$.kind").value("needsValidation"));
        var added = ArgumentCaptor.forClass(PanelRegistration.class);
        verify(catalog).preparePanelSource(eq("app-orders"), added.capture(), same(user), eq(false));
        assertEquals(List.of("first", "hidden", "added"), added.getValue().panelUses().stream().map(ApplicationPanelUse::id).toList());

        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first"), use("hidden").fluentPut("defaultAgent", "disabled-agent")))))
            .andExpect(jsonPath("$.receipt.errors[0].field").value("/panelUses/1/defaultAgent"))
            .andExpect(jsonPath("$.receipt.code").value("APPLICATION_ENTRY_INVALID"));
        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first").fluentPut("inputs", Map.of("term", 1))))))
            .andExpect(jsonPath("$.receipt.errors[0].field").value("/panelUses/0/inputs")).andExpect(jsonPath("$.receipt.errors[0].message").value("Enter an object."));
    }

    @Test
    void replacesAndRemovesOnlyTheSelectedEntry() throws Exception {
        when(catalog.catalogueForm(any(CatalogueFormRequest.class), same(user), eq(Locale.ENGLISH)))
            .thenReturn(of("values", of("entry", entry, "panelUses", List.of(use("first"), use("hidden")))));
        submit("updateEntry", target, of("entryId", "first", "entry", use("replacement")))
            .andExpect(jsonPath("$.kind").value("needsValidation"));
        submit("deleteEntry", target, of("entryId", "first")).andExpect(jsonPath("$.kind").value("needsValidation"));
        submit("deleteEntry", target, of("entryId", "missing")).andExpect(jsonPath("$.receipt.code").value("APPLICATION_ENTRY_UNAVAILABLE"));
        var changes = ArgumentCaptor.forClass(PanelRegistration.class);
        verify(catalog, times(2)).preparePanelSource(eq("app-orders"), changes.capture(), same(user), eq(false));
        assertEquals(List.of("replacement", "hidden"), changes.getAllValues().getFirst().panelUses().stream()
            .map(ApplicationPanelUse::id).toList());
        assertEquals(List.of("hidden"), changes.getAllValues().getLast().panelUses().stream().map(ApplicationPanelUse::id).toList());
    }

    @Test
    void propagatesReferenceOwnerUnavailabilityThroughTheAuthorizedWrite() throws Exception {
        when(catalog.preparePanelSource(eq("app-orders"), any(PanelRegistration.class), same(user), eq(false)))
            .thenThrow(new ResponseStatusException(HttpStatus.SERVICE_UNAVAILABLE, "Panel reference owner unavailable"));

        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first")))))
            .andExpect(status().isServiceUnavailable())
            .andExpect(jsonPath("$.message").value("Panel reference owner unavailable"))
            .andExpect(jsonPath("$.kind").doesNotExist());
    }

    @Test
    void anEmptySubmissionCompletesWithoutWriting() throws Exception {
        submit("save", target, of("values", of("panelUses", List.of(use("ignored"))), "submittedFields", List.of()))
            .andExpect(status().isOk()).andExpect(jsonPath("$.receipt.data.id").value("app-orders"));
        verifyNoInteractions(catalog);
    }

    @Test
    void prepareRequiresTheServiceTokenAndCommitReturnsAnOwnerRefusal() throws Exception {
        var route = "/internal" + ApplicationPanelOperations.ROUTE + "/save";
        mvc.perform(post(route + "/prepare").contentType("application/json").content("{}"))
            .andExpect(status().isForbidden());
        when(catalog.publishValidatedPanelSource(eq("app-orders"), any(), same(user), eq(false), any()))
            .thenThrow(new ResponseStatusException(HttpStatus.CONFLICT, "Registration changed"));
        mvc.perform(post(route + "/commit").header(WorkbenchServiceAuthentication.HEADER, "test-service")
            .contentType("application/json").content("""
            {"applicationId":"app-orders","createOnly":false,"registration":{"panelUses":[]},
             "validation":{"references":{},"candidates":[]}}
            """)).andExpect(status().isOk()).andExpect(jsonPath("$.kind").value("refusal"))
            .andExpect(jsonPath("$.code").value("PRODUCT_WRITE_REFUSED"));
    }

    @Test
    void prepareAndCommitIncludeTheStructuredRefusal() throws Exception {
        when(catalog.preparePanelSource(eq("app-orders"), any(PanelRegistration.class), same(user), eq(false)))
            .thenThrow(new PlatformRefusalException(HttpStatus.FORBIDDEN, "MANAGEMENT_FORBIDDEN", "Permission required",
                Map.of("operation", "applications.save", "operationLabel", "Save applications")));
        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first")))))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.receipt.code").value("MANAGEMENT_FORBIDDEN"))
            .andExpect(jsonPath("$.receipt.error.code").value("MANAGEMENT_FORBIDDEN"))
            .andExpect(jsonPath("$.receipt.error.params.operation").value("applications.save"))
            .andExpect(jsonPath("$.receipt.error.params.operationLabel").value("Save applications"));

        when(catalog.publishValidatedPanelSource(eq("app-orders"), any(), same(user), eq(false), any()))
            .thenThrow(new PlatformRefusalException(HttpStatus.FORBIDDEN, "APPLICATION_FORBIDDEN", "Edit denied",
                Map.of("objectKind", "APPLICATION", "objectKindLabel", "Application", "verb", "EDIT", "verbLabel", "Edit")));
        mvc.perform(post("/internal" + ApplicationPanelOperations.ROUTE + "/save/commit")
            .header(WorkbenchServiceAuthentication.HEADER, "test-service").contentType("application/json").content("""
            {"applicationId":"app-orders","createOnly":false,"registration":{"panelUses":[]},
             "validation":{"references":{},"candidates":[]}}
            """))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.kind").value("refusal"))
            .andExpect(jsonPath("$.error.code").value("APPLICATION_FORBIDDEN"))
            .andExpect(jsonPath("$.error.params.objectKind").value("APPLICATION"))
            .andExpect(jsonPath("$.error.params.verb").value("EDIT"));
    }

    @Test
    void namesOnlyAnEntryVisibleToTheLabelReader() throws Exception {
        when(catalog.catalogueRecord("app-orders", user, Locale.ENGLISH))
            .thenReturn(of("names", of("en", "Orders"), "panelUses", List.of(use("first"))));
        submit("deleteEntry/label", target, of("entryId", "first")).andExpect(jsonPath("$.data.label").value("Orders / first"));
        submit("deleteEntry/label", target, of("entryId", "hidden")).andExpect(jsonPath("$.data.label").value("Orders"));
        submit("addEntry/label", target, of("entry", use("added"))).andExpect(jsonPath("$.data.label").value("Orders / added"));
    }

    @Test
    void rejectsInvalidAndBlankEntryPathsWithLocalizedFieldErrorsNamingTheExpectedRoot() throws Exception {
        when(catalog.catalogueForm(any(CatalogueFormRequest.class), same(user), eq(Locale.SIMPLIFIED_CHINESE)))
            .thenReturn(of("values", of("entry", entry, "panelUses", List.of(use("first")))));

        // Single-entry save with a path outside the application root returns a localized field error on /path naming /applications/app-orders.
        mvc.perform(post("/internal" + ApplicationPanelOperations.ROUTE + "/save/prepare")
                .header(WorkbenchServiceAuthentication.HEADER, "test-service")
                .locale(Locale.SIMPLIFIED_CHINESE).contentType("application/json")
                .content(json.writeValueAsString(Map.of("target", target,
                    "input", of("values", use("first").fluentPut("path", "invalid path?x=1"))))))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.kind").value("completed"))
            .andExpect(jsonPath("$.receipt.kind").value("refusal"))
            .andExpect(jsonPath("$.receipt.code").value("INVALID_REQUEST"))
            .andExpect(jsonPath("$.receipt.errors[0].field").value("/path"))
            .andExpect(jsonPath("$.receipt.errors[0].code").value("invalid_format"))
            .andExpect(jsonPath("$.receipt.errors[0].message").value(org.hamcrest.Matchers.containsString("/applications/app-orders")));

        // Blank path returns a localized required error on /path.
        mvc.perform(post("/internal" + ApplicationPanelOperations.ROUTE + "/save/prepare")
                .header(WorkbenchServiceAuthentication.HEADER, "test-service")
                .locale(Locale.SIMPLIFIED_CHINESE).contentType("application/json")
                .content(json.writeValueAsString(Map.of("target", target,
                    "input", of("values", use("first").fluentPut("path", "   "))))))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.receipt.errors[0].field").value("/path"))
            .andExpect(jsonPath("$.receipt.errors[0].code").value("required"))
            .andExpect(jsonPath("$.receipt.errors[0].message").value("请填写地址。"));

        // Bulk entries save returns localized field error on /panelUses/0/path.
        submit("save", target, of("values", of("entry", entry, "panelUses", List.of(use("first").fluentPut("path", "/wrong/root")))))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.receipt.kind").value("refusal"))
            .andExpect(jsonPath("$.receipt.errors[0].field").value("/panelUses/0/path"))
            .andExpect(jsonPath("$.receipt.errors[0].code").value("invalid_format"))
            .andExpect(jsonPath("$.receipt.errors[0].message").value(org.hamcrest.Matchers.containsString("/applications/app-orders")));
    }

    @Test
    void singleEntryFormDeclaresProductPanelReferenceControlAndBlankNewEntryDoesNotNoOp() throws Exception {
        var form = new ApplicationCatalogueForm(Locale.SIMPLIFIED_CHINESE).entry(
            of("id", "app-orders", "panelUses", List.of()), "__new__", null, ignored -> null);
        var fields = form.getJSONArray("fields");
        JSONObject panelIdField = null;
        for (int i = 0; i < fields.size(); i++) {
            var item = fields.getJSONObject(i);
            if ("/panelId".equals(item.getString("path"))) {
                panelIdField = item;
                break;
            }
        }
        org.junit.jupiter.api.Assertions.assertNotNull(panelIdField);
        assertEquals("reference", panelIdField.getJSONObject("control").getString("kind"));
        assertEquals("platform:ProductPanel", panelIdField.getJSONObject("control").getString("objectType"));
        assertEquals(Boolean.FALSE, panelIdField.getJSONObject("control").getBoolean("multiple"));

        when(catalog.catalogueForm(any(CatalogueFormRequest.class), same(user), eq(Locale.ENGLISH)))
            .thenReturn(of("values", of("entry", entry, "panelUses", List.of(use("first")))));
        when(catalog.preparePanelSource(eq("app-orders"), any(PanelRegistration.class), same(user), eq(false)))
            .thenThrow(new ResponseStatusException(HttpStatus.BAD_REQUEST, "Entry ID is required"));

        submit("save", target, of(
            "values", of("id", "", "pageKey", "", "panelId", "", "path", "/applications/app-orders/", "inMenu", true),
            "submittedFields", List.of()))
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.kind").value("completed"))
            .andExpect(jsonPath("$.receipt.kind").value("refusal"));
    }

    private ResultActions submit(String operation, Map<String, ?> selected, Object input) throws Exception {
        var path = ApplicationPanelOperations.ROUTE + "/" + operation;
        if (!operation.endsWith("/label")) path = "/internal" + path + "/prepare";
        return mvc.perform(post(path).header(WorkbenchServiceAuthentication.HEADER, "test-service")
            .locale(Locale.ENGLISH).contentType("application/json")
            .content(json.writeValueAsString(Map.of("target", selected, "input", input))));
    }

    private JSONObject use(String id) {
        return of("id", id, "pageKey", id, "panelId", "panel-" + id, "path", "/applications/app-orders/" + id, "names", Map.of("en", id));
    }
}
