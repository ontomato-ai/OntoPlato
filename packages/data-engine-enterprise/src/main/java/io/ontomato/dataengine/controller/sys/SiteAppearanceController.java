package io.ontomato.dataengine.controller.sys;

import java.util.Map;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.dao.sys.SiteAppearanceDao.SiteAppearance;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.sys.SiteAppearanceService;
import jakarta.servlet.http.HttpServletResponse;

/** Deployment-wide browser tab appearance. The read is deliberately public for the sign-in page. */
@RestController
@Owned
public class SiteAppearanceController {

    public static final String PATH = "/platform/site-appearance";
    public static final String SAVE_PATH = PATH + "/save";

    private final SiteAppearanceService appearances;

    public SiteAppearanceController(SiteAppearanceService appearances) {
        this.appearances = appearances;
    }

    @GetMapping(PATH)
    public R<SiteAppearance> read(HttpServletResponse response) {
        response.setHeader("Cache-Control", "no-store");
        return R.ok(appearances.read());
    }

    @PostMapping(SAVE_PATH)
    public R<SiteAppearance> save(@RequestBody Map<String, Object> body) {
        return R.ok(appearances.save(body));
    }
}
