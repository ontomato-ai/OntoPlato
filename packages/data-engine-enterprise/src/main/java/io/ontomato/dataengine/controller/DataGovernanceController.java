package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.annotation.JsonProperty;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.DataGovernanceSsoSvc;
import io.ontomato.dataengine.service.DataGovernanceSsoSvc.Requester;
import io.ontomato.dataengine.service.sys.bean.UserDetail;
import io.ontomato.dataengine.util.SystemUtils;
import lombok.RequiredArgsConstructor;

/**
 * The "data governance" tab's jump address. It needs a logged-in user and no further business permission,
 * exactly like the workbench route it replaces; the response keeps that route's shape so the tab is
 * unchanged until it moves into the Ontology Manager.
 */
@RestController
@Owned
@RequestMapping("/data-governance")
@RequiredArgsConstructor
public class DataGovernanceController {

    private final DataGovernanceSsoSvc ssoSvc;

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record SsoUrlResult(boolean success, @JsonProperty("redirect_url") String redirectUrl, String code,
            String error) {

        static SsoUrlResult ok(String redirectUrl) {
            return new SsoUrlResult(true, redirectUrl, null, null);
        }

        static SsoUrlResult failure(String code, String error) {
            return new SsoUrlResult(false, null, code, error);
        }
    }
    @GetMapping("/sso-url")
    public ResponseEntity<SsoUrlResult> ssoUrl(
            @RequestParam(value = "target_path", required = false) String targetPath,
            @RequestParam(value = "entry_type", required = false) String entryType) {
        User user = SystemUtils.getCurUser();
        if (user == null) {
            return ResponseEntity.status(401).body(SsoUrlResult.failure("AUTH_REQUIRED", "未授权访问，缺少有效令牌"));
        }
        String domainName = user instanceof UserDetail detail ? detail.getDomainName() : null;
        Requester identity = new Requester(user.getId(), user.getLoginCode(), user.getUserName(), domainName);
        String target = targetPath == null || targetPath.isEmpty() ? "/overview" : targetPath;
        String entry = entryType == null ? "" : entryType.trim();
        try {
            return ResponseEntity.ok(SsoUrlResult.ok(ssoSvc.createSsoUrl(identity, target, entry)));
        } catch (DataGovernanceSsoSvc.SsoException e) {
            return ResponseEntity.status(e.status()).body(SsoUrlResult.failure(e.code(), e.getMessage()));
        }
    }
}
