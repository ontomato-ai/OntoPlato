package io.ontomato.dataengine.gewu;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.dao.sys.CSysDomain;
import io.ontomato.dataengine.dao.sys.SysDomainDao;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.impl.FunctionCodeExplanationValidator;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.List;
import java.util.UUID;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.core.Ordered;
import org.springframework.core.annotation.Order;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

/** Opt-in DataGov package. Uses ordinary Python execution; no API credentials,
 * platform ontology, access grants or background business writes. */
@Slf4j
@Component
@Order(Ordered.LOWEST_PRECEDENCE)
public final class GewuCapabilities implements ApplicationRunner {
    private final SysDomainDao domains;
    private final FunctionDao functions;
    private final MetricViewDao metrics;
    private final ActionDao actions;
    private final JdbcTemplate jdbc;
    private final TransactionTemplate tx;
    private final List<String> enabled;

    public GewuCapabilities(SysDomainDao domains, FunctionDao functions, ActionDao actions, MetricViewDao metrics, JdbcTemplate jdbc,
            PlatformTransactionManager manager, @Value("${GEWU_BUILTIN_DOMAINS:}") String configured) {
        this.domains = domains;
        this.functions = functions;
        this.metrics = metrics;
        this.actions = actions;
        this.jdbc = jdbc;
        this.tx = new TransactionTemplate(manager);
        this.enabled = Arrays.stream(configured.split(",")).map(String::trim).filter(s -> !s.isEmpty()).toList();
    }

    @Override public void run(ApplicationArguments args) {
        if (enabled.isEmpty()) return;
        try {
            for (var domain : domains.queryList(new CSysDomain())) {
                String id = domain.getId();
                if (id == null || id.isBlank() || (!enabled.contains("*") && !enabled.contains(id))) continue;
                try {
                    Function read = definition(id, false);
                    Action action = prepareAction(id);
                    tx.executeWithoutResult(status -> install(id, read, action));
                } catch (Exception failure) {
                    log.error("Gewu builtin installation failed for domain {}", id, failure);
                }
                try {
                    var metric = syncTaskMetric(id);
                    tx.executeWithoutResult(status -> installSyncMetric(metric));
                } catch (Exception failure) {
                    log.error("Gewu sync task metric installation failed for domain {}", id, failure);
                }
            }
        } catch (Exception failure) {
            log.error("Gewu domain enumeration failed", failure);
        }
    }

    private static String id(String domain, String member) {
        return UUID.nameUUIDFromBytes(("gewu:1:" + domain + ":" + member).getBytes(StandardCharsets.UTF_8)).toString();
    }

    private static FunctionFile file(String resource, String path) throws IOException {
        var content = new ClassPathResource("gewu/" + resource).getContentAsString(StandardCharsets.UTF_8);
        return new FunctionFile(path, content.replace("\r\n", "\n"));
    }

    private static Parameter input(String name, String description) {
        var p = new Parameter();
        p.setName(name);
        p.setType(Parameter.TYPE_STRING);
        p.setDescription(description);
        p.setValue("");
        return p;
    }

    static Function definition(String domain, boolean prepare) throws IOException {
        var f = new Function();
        var key = prepare ? "prepare-table" : "inspect-proposal";
        f.setId(id(domain, key));
        f.setDomainId(domain);
        f.setOrigin(Function.ORIGIN_SYSTEM);
        f.setCreatedBy("system");
        f.setName(prepare ? "格物·组装单表建模草稿" : "格物·核对直映提案");
        f.setDescription(prepare ? "从传入的直映提案提取指定表的对象、身份字段和属性来源，仅返回草稿载荷，不保存或发布。"
                : "按表统计传入的直映提案中的属性、身份字段和已有关联属性，检查来源一致性。不查询正式本体。");
        f.setOperation(prepare ? Function.OPERATION_WRITE : Function.OPERATION_READ);
        f.setSourceArtifact(JSONObject.of("kind", "gewu-modeling", "version", 1, "operation", key));
        var receipt = input("proposal_json", "当前授权项目的 DataGov 直映提案 JSON（不含样本行）");
        f.setParameters(prepare ? List.of(receipt, input("table_name", "提案来源表名")) : List.of(receipt));
        var files = List.of(file(prepare ? "prepare.py" : "inspect.py", "main.py"), file("proposal.py", "proposal.py"));
        f.setFiles(files);
        f.setCodeHash(FunctionPackage.hash(files));
        f.setExplanationVersion(Function.EXPLANATION_VERSION);
        var segments = new JSONArray();
        for (var file : files) {
            segments.add(JSONObject.of("file", file.getPath(), "kind", "COMPUTE", "title", f.getDescription(),
                    "codeRange", JSONObject.of("start", 1, "end", FunctionPackage.countLines(file.getContent()))));
        }
        f.setCodeSegments(FunctionCodeExplanationValidator.verifiedSegments(files, segments));
        if (prepare) {
            f.setFrozenWriteClasses(List.of());
        } else {
            var labels = JSONObject.of("project_id", "项目编号", "ontology_id", "本体编号", "datasource_id", "来源编号",
                    "table_name", "来源表", "class_name", "对象", "attribute_count", "属性数",
                    "identity_count", "身份字段数", "existing_count", "已有关联属性数");
            var columns = new JSONArray();
            labels.forEach((name, label) -> columns.add(JSONObject.of("key", name, "transform",
                    "从参数 proposal_json 的直映提案按表提取或统计：" + label, "sources", new JSONArray())));
            var returns = new ReturnDef();
            returns.setColumnLabels(labels);
            returns.setSourceAnalysis(FunctionPackage.toSourceAnalysis(columns, labels, List.of()));
            f.setReturnDef(returns);
        }
        FunctionDao.requireSupported(f, "zh-CN");
        if (!FunctionPackage.isExplanationReady(f)) throw new IllegalStateException(FunctionPackage.explanationGap(f));
        return f;
    }

    private static Parameter counter(String name, String description) {
        var parameter = input(name, description);
        parameter.setType(Parameter.TYPE_NUMBER);
        parameter.setValue(0);
        return parameter;
    }

    static MetricView syncTaskMetric(String domain) throws IOException {
        var f = new Function();
        f.setId(id(domain, "sync-task-counts"));
        f.setDomainId(domain);
        f.setOrigin(Function.ORIGIN_SYSTEM);
        f.setCreatedBy("system");
        f.setOperation(Function.OPERATION_READ);
        f.setName("格物·同步任务状态汇总");
        f.setDescription("按同一项目、同一时点传入的服务回执，合计标准批次和自定义流程的进行中与失败历史。批次失败含部分完成，不重复加计 API 派发，不按当前分页统计。");
        f.setSourceArtifact(JSONObject.of("kind", "gewu-sync", "version", 1, "operation", "task-counts"));
        f.setParameters(List.of(counter("active_count", "进行中的标准批次"), counter("failed_count", "失败或部分完成的标准批次"),
                counter("execution_active_count", "进行中的自定义流程"), counter("execution_failed_count", "失败的自定义流程")));
        var files = List.of(file("sync_tasks.py", "main.py"));
        f.setFiles(files);
        f.setCodeHash(FunctionPackage.hash(files));
        f.setExplanationVersion(Function.EXPLANATION_VERSION);
        var segments = new JSONArray();
        segments.add(JSONObject.of("file", "main.py", "kind", "COMPUTE", "title", f.getDescription(),
                "codeRange", JSONObject.of("start", 1, "end", FunctionPackage.countLines(files.get(0).getContent()))));
        f.setCodeSegments(FunctionCodeExplanationValidator.verifiedSegments(files, segments));
        var labels = JSONObject.of("active", "进行中", "failed", "失败历史");
        var columns = new JSONArray();
        labels.forEach((key, label) -> columns.add(JSONObject.of("key", key, "transform",
                label + "：" + key + "_count + execution_" + key + "_count", "sources", new JSONArray())));
        var result = new ReturnDef();
        result.setColumnLabels(labels);
        result.setSourceAnalysis(FunctionPackage.toSourceAnalysis(columns, labels, List.of()));
        f.setReturnDef(result);
        FunctionDao.requireSupported(f, "zh-CN");
        if (!FunctionPackage.isExplanationReady(f)) throw new IllegalStateException(FunctionPackage.explanationGap(f));
        var metric = new MetricView();
        metric.setId(id(domain, "sync-task-metric"));
        metric.setDomainId(domain);
        metric.setName(f.getName());
        metric.setDescription(f.getDescription());
        metric.setFunction(f);
        metric.setOrigin(MetricView.ORIGIN_SYSTEM);
        metric.setStatus(MetricView.STATUS_PUBLISHED);
        metric.setReviewedBy("system");
        metric.setCreatedBy("system");
        metric.setCreateTimestamp(System.currentTimeMillis());
        metric.setModifyTimestamp(metric.getCreateTimestamp());
        metric.setAdopted(true);
        metric.setBindings(List.of());
        metric.setMatchQuestions(java.util.Set.of("根据格物同步任务回执，进行中和失败历史各有多少？"));
        return metric;
    }

    void installSyncMetric(MetricView metric) {
        var domain = metric.getDomainId();
        jdbc.queryForList("SELECT pg_advisory_xact_lock(hashtext(?))", "gewu:capabilities:" + domain);
        boolean hasRead = installed(metric.getFunction());
        var current = metrics.queryById(metric.getId(), domain);
        if (current != null) {
            var existing = (MetricView) current[0];
            if (!hasRead || !MetricView.ORIGIN_SYSTEM.equals(existing.getOrigin()) || !domain.equals(existing.getDomainId())
                    || !metric.getFunction().getId().equals(current[1])) throw new IllegalStateException("Occupied Gewu metric ID");
            return; // Never reset an administrator's publication or review decision.
        }
        if (Boolean.TRUE.equals(jdbc.queryForObject("SELECT EXISTS(SELECT 1 FROM metric_view WHERE id=?)",
                Boolean.class, metric.getId()))) throw new IllegalStateException("Occupied Gewu metric ID");
        if (!hasRead) functions.save(metric.getFunction(), "zh-CN");
        // Packaged configuration has no precomputed embedding. Rebuild via the normal domain vector job.
        metrics.insertDomainConfig(metric, metric.getName() + "\n" + metric.getDescription(), null, List.of());
    }

    static Action prepareAction(String domain) throws IOException {
        var f = definition(domain, true);
        var a = new Action();
        a.setId(id(domain, "prepare-table-action"));
        a.setFunction(f);
        a.setDomainId(domain);
        a.setName(f.getName());
        a.setDescription(f.getDescription());
        a.setOrigin(Action.ORIGIN_SYSTEM);
        a.setCreatedBy("system");
        a.setReviewedBy("system");
        a.setStatus(Action.STATUS_PUBLISHED);
        a.setAdopted(true);
        a.setApprovalMode(Action.APPROVAL_AUTO);
        return a;
    }

    // Built-in IDs are immutable. Never patch over user resources or reset approvals.
    private boolean installed(Function expected) {
        var f = functions.queryById(expected.getId());
        if (f == null) {
            if (Boolean.TRUE.equals(jdbc.queryForObject("SELECT EXISTS(SELECT 1 FROM function WHERE id=?)",
                    Boolean.class, expected.getId()))) throw new IllegalStateException("Occupied Gewu function ID");
            return false;
        }
        if (!Function.ORIGIN_SYSTEM.equals(f.getOrigin()) || !expected.getDomainId().equals(f.getDomainId())
                || !expected.getOperation().equals(f.getOperation()) || !expected.getCodeHash().equals(f.getCodeHash())
                || !expected.getSourceArtifact().equals(f.getSourceArtifact()) || !FunctionPackage.isExplanationReady(f))
            throw new IllegalStateException("Unexpected existing Gewu function definition");
        return true;
    }

    void install(String domain, Function read, Action action) {
        jdbc.queryForList("SELECT pg_advisory_xact_lock(hashtext(?))", "gewu:capabilities:" + domain);
        var current = actions.queryById(action.getId());
        boolean hasWrite = installed(action.getFunction());
        if (current != null) {
            Action existing = (Action) current[0];
            if (!hasWrite || !domain.equals(existing.getDomainId()) || !Action.ORIGIN_SYSTEM.equals(existing.getOrigin())
                    || !action.getFunction().getId().equals(current[1]))
                throw new IllegalStateException("Occupied Gewu action ID");
        } else if (hasWrite || Boolean.TRUE.equals(jdbc.queryForObject("SELECT EXISTS(SELECT 1 FROM action WHERE id=?)",
                Boolean.class, action.getId()))) {
            throw new IllegalStateException("Incomplete Gewu action registration");
        }
        boolean hasRead = installed(read);
        if (!hasRead) functions.save(read, "zh-CN");
        if (current == null) actions.saveDraft(action, "zh-CN");
        log.info("Gewu builtin proposal check and draft assembly ready for domain {}, newRead={}, newAction={}",
                domain, !hasRead, current == null);
    }
}
