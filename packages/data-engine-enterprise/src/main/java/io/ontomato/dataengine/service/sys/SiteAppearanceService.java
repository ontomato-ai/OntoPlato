package io.ontomato.dataengine.service.sys;

import java.util.Base64;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.server.ResponseStatusException;

import io.ontomato.dataengine.dao.sys.SiteAppearanceDao;
import io.ontomato.dataengine.dao.sys.SiteAppearanceDao.SiteAppearance;
import io.ontomato.dataengine.util.SystemUtils;

/** Reads and changes the deployment-wide browser tab appearance; only the domainless superAdmin may change it. */
@Service
public class SiteAppearanceService {

    private static final int MAX_TITLE_LENGTH = 60;
    private static final int MAX_FAVICON_LENGTH = 100_000;
    private static final String PNG_PREFIX = "data:image/png;base64,";
    private static final Pattern PNG_DATA_URL = Pattern.compile("data:image/png;base64,[A-Za-z0-9+/]+={0,2}");
    private static final byte[] PNG_SIGNATURE = new byte[] {
            (byte) 0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a };
    private static final SiteAppearance EMPTY = new SiteAppearance("", "");

    private final SiteAppearanceDao appearances;

    public SiteAppearanceService(SiteAppearanceDao appearances) {
        this.appearances = appearances;
    }

    public SiteAppearance read() {
        return appearances.read().orElse(EMPTY);
    }

    public SiteAppearance save(Map<String, Object> body) {
        var user = SystemUtils.getCurUser();
        if (user == null || !SystemUtils.SUPER_ADMIN.equals(user.getId()) || user.getDomainId() != null)
            throw new ResponseStatusException(HttpStatus.FORBIDDEN, "Only superAdmin can change the site appearance");
        SiteAppearance appearance = validate(body);
        appearances.save(appearance);
        return appearance;
    }

    public static SiteAppearance validate(Map<String, Object> body) {
        if (body == null || !body.keySet().equals(Set.of("title", "favicon"))
                || !(body.get("title") instanceof String title) || !(body.get("favicon") instanceof String favicon))
            throw invalid();
        title = title.trim();
        if (title.length() > MAX_TITLE_LENGTH || !validFavicon(favicon)) throw invalid();
        return new SiteAppearance(title, favicon);
    }

    private static boolean validFavicon(String value) {
        if (value.isEmpty()) return true;
        if (value.length() > MAX_FAVICON_LENGTH || !PNG_DATA_URL.matcher(value).matches()) return false;
        final byte[] bytes;
        try {
            bytes = Base64.getDecoder().decode(value.substring(PNG_PREFIX.length()));
        } catch (IllegalArgumentException invalid) {
            return false;
        }
        if (bytes.length < 24) return false;
        for (int i = 0; i < PNG_SIGNATURE.length; i++) if (bytes[i] != PNG_SIGNATURE[i]) return false;
        return bytes[12] == 'I' && bytes[13] == 'H' && bytes[14] == 'D' && bytes[15] == 'R'
                && int32(bytes, 16) == 128 && int32(bytes, 20) == 128;
    }

    private static long int32(byte[] bytes, int offset) {
        return ((long) (bytes[offset] & 0xff) << 24) | ((long) (bytes[offset + 1] & 0xff) << 16)
                | ((long) (bytes[offset + 2] & 0xff) << 8) | (bytes[offset + 3] & 0xffL);
    }

    private static ResponseStatusException invalid() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, "Invalid site appearance");
    }
}
