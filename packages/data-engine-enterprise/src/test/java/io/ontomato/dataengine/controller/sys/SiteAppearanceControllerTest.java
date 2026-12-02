package io.ontomato.dataengine.controller.sys;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.mockStatic;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import java.util.Base64;
import java.util.HashMap;
import java.util.Map;

import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SiteAppearanceDao;
import io.ontomato.dataengine.dao.sys.SiteAppearanceDao.SiteAppearance;
import io.ontomato.dataengine.service.sys.SiteAppearanceService;
import io.ontomato.dataengine.util.SystemUtils;

class SiteAppearanceControllerTest {

    @Test
    void validatesTheStrictStoredShape() {
        String favicon = png128DataUrl();
        SiteAppearance appearance = SiteAppearanceService.validate(Map.of("title", "  Example  ", "favicon", favicon));
        assertEquals(new SiteAppearance("Example", favicon), appearance);
        assertEquals(new SiteAppearance("", ""), SiteAppearanceService.validate(Map.of("title", "", "favicon", "")));
    }

    @Test
    void refusesUnknownKeysLongTitlesAndNon128Pngs() {
        Map<String, Object> extra = new HashMap<>();
        extra.put("title", "");
        extra.put("favicon", "");
        extra.put("other", true);
        assertBadRequest(extra);
        assertBadRequest(Map.of("title", "x".repeat(61), "favicon", ""));
        assertBadRequest(Map.of("title", "", "favicon", "data:image/svg+xml;base64,AAAA"));
    }

    @Test
    void onlyTheDomainlessSuperAdminMayWrite() {
        SiteAppearanceDao dao = mock(SiteAppearanceDao.class);
        SiteAppearanceService service = new SiteAppearanceService(dao);
        User domainSuperAdmin = user(SystemUtils.SUPER_ADMIN, "domain-a");
        User ordinaryAccount = user("ordinary", null);

        assertForbiddenWrite(service, null);
        assertForbiddenWrite(service, domainSuperAdmin);
        assertForbiddenWrite(service, ordinaryAccount);
        verifyNoInteractions(dao);
    }

    private static void assertForbiddenWrite(SiteAppearanceService service, User caller) {
        try (var identity = mockStatic(SystemUtils.class)) {
            identity.when(SystemUtils::getCurUser).thenReturn(caller);
            ResponseStatusException error = assertThrows(ResponseStatusException.class,
                    () -> service.save(Map.of("title", "", "favicon", "")));
            assertEquals(HttpStatus.FORBIDDEN, error.getStatusCode());
        }
    }

    private static User user(String id, String domainId) {
        User user = mock(User.class);
        when(user.getId()).thenReturn(id);
        when(user.getDomainId()).thenReturn(domainId);
        return user;
    }

    private static void assertBadRequest(Map<String, Object> body) {
        ResponseStatusException error = assertThrows(ResponseStatusException.class,
                () -> SiteAppearanceService.validate(body));
        assertEquals(HttpStatus.BAD_REQUEST, error.getStatusCode());
    }

    private static String png128DataUrl() {
        byte[] bytes = new byte[24];
        byte[] signature = new byte[] { (byte) 0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a };
        System.arraycopy(signature, 0, bytes, 0, signature.length);
        bytes[12] = 'I';
        bytes[13] = 'H';
        bytes[14] = 'D';
        bytes[15] = 'R';
        bytes[19] = (byte) 128;
        bytes[23] = (byte) 128;
        return "data:image/png;base64," + Base64.getEncoder().encodeToString(bytes);
    }
}
