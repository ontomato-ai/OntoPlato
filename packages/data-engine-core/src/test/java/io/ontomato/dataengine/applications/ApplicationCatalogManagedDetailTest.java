package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Decision;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ObjectAccess;
import java.util.List;
import java.util.Map;
import java.util.Locale;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.transaction.support.TransactionTemplate;

class ApplicationCatalogManagedDetailTest {

    @Test
    void catalogueRecordAndBuilderRecordExposeManagedStatusAndLocalizedReason() {
        var access = mock(ApplicationAccess.class);
        var authorization = EntryAuthorizationFixture.allowEntries();
        var catalog = spy(new ApplicationCatalog(
            mock(JdbcTemplate.class),
            mock(TransactionTemplate.class),
            access,
            "{}",
            mock(ApplicationIconCatalog.class),
            mock(SaTokenIdentityService.class),
            mock(MemberPrincipalDirectory.class),
            authorization,
            EntryAuthorizationFixture.allPanelsPresent()
        ));

        var user = mock(User.class);
        when(user.getId()).thenReturn("u-1");
        when(user.getDomainId()).thenReturn("d-1");
        var app = JSONObject.of(
            "id", "app-managed",
            "domainId", "d-1",
            "names", JSONObject.of("en", "Managed App", "zh-CN", "受管应用"),
            "descriptions", new JSONObject(),
            "icon", "pages",
            "entry", JSONObject.of("path", "/applications/app-managed", "renderer", "panels"),
            "panelUses", List.of(),
            "groups", List.of(),
            "panelSettings", new JSONObject(),
            "allowStandalone", true
        );
        doReturn(List.of(app)).when(catalog).all();
        EntryAuthorizationFixture.allowEdit(authorization, user, app);

        when(access.isManagedApplication("d-1", "app-managed")).thenReturn(true);
        var zhReason = MarketInstallationStore.managedMessage(Locale.SIMPLIFIED_CHINESE);
        when(access.managedApplicationReason(Locale.SIMPLIFIED_CHINESE)).thenReturn(zhReason);

        var detail = catalog.catalogueRecord("app-managed", user, Locale.SIMPLIFIED_CHINESE);
        assertEquals(true, detail.getBoolean("managed"));
        assertEquals(zhReason, detail.getString("managedReason"));

        var builderRecord = catalog.builderProjectRecord("app-managed", user, Locale.SIMPLIFIED_CHINESE, true);
        assertEquals(true, builderRecord.getBoolean("managed"));
        assertEquals(zhReason, builderRecord.getString("managedReason"));

        when(access.isManagedApplication("d-1", "app-managed")).thenReturn(false);
        var unmanaged = catalog.catalogueRecord("app-managed", user, Locale.SIMPLIFIED_CHINESE);
        assertFalse(unmanaged.containsKey("managed"));
        assertFalse(unmanaged.containsKey("managedReason"));
    }

    @Test
    void builderReadsExposeEditVocabularyOnlyAfterCatalogueAdmission() throws Exception {
        var authorization = EntryAuthorizationFixture.entries((actor, entry) -> "reader".equals(actor.userId()));
        var identity = mock(SaTokenIdentityService.class);
        var catalog = spy(new ApplicationCatalog(mock(JdbcTemplate.class), mock(TransactionTemplate.class),
            mock(ApplicationAccess.class), "{}", mock(ApplicationIconCatalog.class), identity,
            mock(MemberPrincipalDirectory.class), authorization, EntryAuthorizationFixture.allPanelsPresent()));
        var use = new ApplicationPanelUse("main", "builder-main", "panel", "/applications/app/main", null, Map.of("en", "Main"));
        var app = JSONObject.of("id", "app", "domainId", "domain", "entry",
            JSONObject.of("path", "/applications/app", "renderer", "panels"), "panelUses", List.of(use));
        doReturn(List.of(app)).when(catalog).all();
        var params = Map.<String, Object>of("objectKind", "APPLICATION", "objectKindLabel", "Application",
            "verb", "EDIT", "verbLabel", "Edit");
        when(authorization.decide(any(), any(ObjectAccess.class)))
            .thenReturn(new Decision(false, "OBJECT_FORBIDDEN", "Edit denied", params));

        var user = mock(User.class);
        when(user.getDomainId()).thenReturn("domain");
        when(identity.getCurrentUser()).thenReturn(user);
        var mvc = MockMvcBuilders.standaloneSetup(new ApplicationController(catalog, identity,
            new WorkbenchServiceAuthentication("service"), null, null)).setControllerAdvice(new ApplicationErrors()).build();

        for (var purpose : Map.of("builder-edit", "FORBIDDEN", "builder-snapshot", "PRODUCT_FORBIDDEN").entrySet()) {
            var request = get("/platform/applications/catalogue/app").param("purpose", purpose.getKey());
            when(user.getId()).thenReturn("reader");
            mvc.perform(request).andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value(purpose.getValue()))
                .andExpect(jsonPath("$.params", org.hamcrest.Matchers.is(params)))
                .andExpect(jsonPath("$.data").doesNotExist());

            when(user.getId()).thenReturn("hidden");
            mvc.perform(request).andExpect(status().isNotFound()).andExpect(jsonPath("$.params").doesNotExist());
        }

        EntryAuthorizationFixture.allowEdit(authorization, user, app);
        app.getJSONObject("entry").put("renderer", "native");
        for (var purpose : List.of("builder-edit", "builder-snapshot")) {
            mvc.perform(get("/platform/applications/catalogue/app").param("purpose", purpose))
                .andExpect(status().isForbidden()).andExpect(jsonPath("$.code").value("FORBIDDEN"))
                .andExpect(jsonPath("$.params").doesNotExist());
        }
    }
}
