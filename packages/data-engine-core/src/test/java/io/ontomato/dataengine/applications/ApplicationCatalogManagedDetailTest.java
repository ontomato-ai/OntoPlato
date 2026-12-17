package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.Mockito.*;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.MarketInstallationStore;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.sys.impl.MemberPrincipalDirectory;
import java.util.List;
import java.util.Locale;
import org.junit.jupiter.api.Test;
import org.springframework.jdbc.core.JdbcTemplate;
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
}
