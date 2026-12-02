package io.ontomato.dataengine.controller;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.impl.DomainSvcImpl;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.FunctionReExplainJobService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.sys.UserSvc;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseStatus;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

@RestController
@Owned
@RequestMapping("/function/explanation-backfill")
public class FunctionExplanationBackfillController {
    private final DomainSvcImpl domains;
    private final FunctionReExplainJobService jobs;
    private final FunctionDao functions;

    public FunctionExplanationBackfillController(DomainSvcImpl domains, FunctionReExplainJobService jobs, FunctionDao functions) {
        this.domains = domains;
        this.jobs = jobs;
        this.functions = functions;
    }

    @PostMapping
    @ResponseStatus(HttpStatus.ACCEPTED)
    public JSONObject start(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, defaultValue = "en") String language,
            @RequestParam(value = "domainId", required = false) String domainId) {
        var user = UserSvc.requireSuperAdmin(language.startsWith("zh")
                ? "只有超管可以发起函数解释补缺。"
                : "Only a super administrator can start function explanation backfill.");
        return JSONObject.of("success", true, "data",
                jobs.startBackfill(domainIds(domainId), user.getId(), user.getUserName(), language));
    }

    @GetMapping("/readiness")
    public JSONObject readiness(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, defaultValue = "en") String language,
            @RequestParam(value = "domainId", required = false) String domainId) {
        requireViewer(language);
        var results = new JSONObject();
        for (var domain : domainIds(domainId)) {
            results.put(domain, functions.queryExecutableByDomain(domain).stream().map(function -> {
                boolean ready = FunctionPackage.isExplanationReady(function);
                var segments = function.getCodeSegments();
                return JSONObject.of("id", function.getId(), "operation", function.getOperation(), "ready", ready,
                        "missingSegments", ready && (segments == null || segments.isEmpty()));
            }).toList());
        }
        return JSONObject.of("success", true, "data", results);
    }

    @GetMapping("/{jobId}")
    public JSONObject status(@PathVariable String jobId,
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, defaultValue = "en") String language) {
        var user = requireViewer(language);
        return JSONObject.of("success", true, "data", jobs.backfillStatus(jobId, user.getId()));
    }

    private static User requireViewer(String language) {
        return UserSvc.requireSuperAdmin(language.startsWith("zh")
                ? "只有超管可以查看函数解释补缺任务。"
                : "Only a super administrator can view function explanation backfill jobs.");
    }

    private List<String> domainIds(String domainId) {
        var ids = domains.listDomainIds();
        if (domainId == null) return ids;
        if (!ids.contains(domainId)) {
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Domain not found");
        }
        return List.of(domainId);
    }
}
