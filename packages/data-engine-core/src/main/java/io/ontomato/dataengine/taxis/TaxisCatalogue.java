package io.ontomato.dataengine.taxis;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.function.ReturnDef;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.service.FunctionPackage;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static io.ontomato.dataengine.taxis.TaxisBridge.id;

final class TaxisCatalogue {
    private final TaxisBridge bridge;
    private final ActionDao actions;
    private final FunctionDao functions;
    private final MetricViewDao metrics;

    TaxisCatalogue(TaxisBridge bridge, ActionDao actions, FunctionDao functions, MetricViewDao metrics) {
        this.bridge = bridge;
        this.actions = actions;
        this.functions = functions;
        this.metrics = metrics;
    }

    static Action action(String domain, String actor, String operation, List<String> views) {
        var f = new Function();
        f.setDomainId(domain);
        f.setId(id(domain, "command:" + operation));
        f.setName("Taxis · " + operation);
        f.setDescription("Taxis " + operation);
        f.setOrigin(Function.ORIGIN_SYSTEM);
        f.setOperation(Function.OPERATION_WRITE);
        f.setFiles(TaxisBridge.FILES);
        f.setCodeHash(FunctionPackage.hash(f.getFiles()));
        f.setCreatedBy(actor);
        f.setSourceArtifact(JSONObject.of("kind", "taxis-native", "version", 1, "operation", operation));
        f.setExplanationVersion(Function.EXPLANATION_VERSION);
        f.setCodeSegments(JSONArray.of(JSONObject.of("kind", "UPDATE_OBJECT", "className", TaxisBridge.PROJECT)));
        f.setFrozenWriteClasses(new ArrayList<>(views));
        var parameters = new ArrayList<Parameter>();
        var names = new ArrayList<>(List.of("command_id", "payload"));
        if (TaxisBridge.target(operation) != null) names.addAll(List.of("project_id", "expected_revision"));
        for (String name : names) {
            var parameter = new Parameter();
            parameter.setType(Parameter.TYPE_STRING);
            parameter.setName(name);
            parameter.setValue("");
            parameter.setDescription("payload".equals(name) ? "Taxis " + operation + " JSON" : name);
            parameters.add(parameter);
        }
        f.setParameters(parameters);
        var action = new Action();
        action.setId(id(domain, operation));
        action.setDomainId(domain);
        action.setName(f.getName());
        action.setDescription(f.getDescription());
        action.setFunction(f);
        action.setOrigin(Action.ORIGIN_SYSTEM);
        action.setStatus(Action.STATUS_PUBLISHED);
        action.setAdopted(true);
        action.setApprovalMode(Action.APPROVAL_AUTO);
        action.setTarget(TaxisBridge.target(operation));
        action.setCreatedBy(actor);
        action.setReviewedBy(actor);
        return action;
    }

    Map<String, String> registerActions(String domain, String actor, List<String> views) {
        var ids = new LinkedHashMap<String, String>();
        for (var operation : TaxisBridge.OPERATIONS) {
            var expected = action(domain, actor, operation, views);
            var row = actions.queryById(expected.getId());
            var function = functions.queryById(expected.getFunction().getId());
            if (row == null && function == null) {
                actions.saveDraft(expected, "zh-CN");
            } else {
                if (row == null || function == null || !function.getId().equals(row[1]))
                    throw new IllegalStateException("Occupied Taxis function or action ID");
                var existing = (Action) row[0];
                existing.setFunction(function);
                if (!bridge.supports(existing)) throw new IllegalStateException("Taxis action contract changed");
            }
            ids.put(operation, expected.getId());
        }
        return ids;
    }

    static MetricView metric(String domain, String actor, String view, List<Map<String, Object>> classes) {
        var definition = classes.stream().filter(c -> view.equals(c.get("className"))).findFirst().orElseThrow();
        var labels = new JSONObject();
        var fields = new JSONArray();
        for (var attr : (List<?>) definition.get("attrs")) {
            var column = (Map<?, ?>) attr;
            String key = column.get("name").toString();
            labels.put(key, column.get("showName") == null ? key : column.get("showName"));
            fields.add(JSONObject.of("variable", "r", "field", key, "as", key));
        }
        var pattern = JSONObject.of("objects", JSONArray.of(JSONObject.of("idx", 0, "variable", "r", "class", view)),
                "pattern_logic", "and");
        var output = JSONObject.of("to_user", true, "fields", fields, "limit", JSONObject.of("offset", 0, "count", 200));
        var step = JSONObject.of("graph", JSONObject.of("patterns", JSONArray.of(pattern), "pattern_logic", "and"), "output", output);
        var query = JSONObject.of("problem", "Taxis " + view, "answer", JSONObject.of("steps", JSONArray.of(step)));
        var files = FunctionPackage.fromDsl(query);
        var explanation = FunctionPackage.buildPureDslExplanation(files, labels, classes, "zh-CN");
        var f = new Function();
        f.setDomainId(domain);
        f.setId(id(domain, "read:" + view));
        f.setName("Taxis · " + definition.get("showName"));
        f.setDescription("Taxis " + view);
        f.setCreatedBy(actor);
        f.setOrigin(Function.ORIGIN_SYSTEM);
        f.setSourceArtifact(JSONObject.of("kind", "taxis-read", "version", 1, "view", view));
        f.setOperation(Function.OPERATION_READ);
        f.setFiles(files);
        f.setParameters(List.of());
        f.setCodeSegments(explanation.codeSegments());
        f.setBusinessMeaning(explanation.businessMeaning());
        f.setCodeHash(explanation.codeHash());
        f.setExplanationVersion(explanation.explanationVersion());
        var returns = new ReturnDef();
        returns.setColumnLabels(FunctionPackage.extractLabels(explanation.sourceAnalysis()));
        returns.setSourceAnalysis(explanation.sourceAnalysis());
        returns.setClassNames(FunctionPackage.sourceClasses(explanation.sourceAnalysis()));
        returns.setIsVoid(false);
        f.setReturnDef(returns);
        var metric = new MetricView();
        metric.setId(id(domain, "metric:" + view));
        metric.setDomainId(domain);
        metric.setName(f.getName());
        metric.setDescription(f.getDescription());
        metric.setFunction(f);
        metric.setOrigin(MetricView.ORIGIN_SYSTEM);
        metric.setStatus(MetricView.STATUS_PUBLISHED);
        metric.setReviewedBy(actor);
        metric.setCreatedBy(actor);
        metric.setCreateTimestamp(System.currentTimeMillis());
        metric.setModifyTimestamp(metric.getCreateTimestamp());
        metric.setAdopted(true);
        metric.setBindings(List.of());
        metric.setMatchQuestions(Set.of(f.getName()));
        return metric;
    }

    Map<String, String> registerMetrics(String domain, String actor, List<String> views, List<Map<String, Object>> classes) {
        var ids = new LinkedHashMap<String, String>();
        for (String view : views) {
            var metric = metric(domain, actor, view, classes);
            var existing = metrics.queryById(metric.getId(), domain);
            var current = functions.queryById(metric.getFunction().getId());
            if (existing == null && current == null) {
                functions.save(metric.getFunction(), "zh-CN");
                metrics.insertDomainConfig(metric, metric.getDescription(), null, List.of());
            } else if (existing == null || current == null || !current.getId().equals(existing[1])
                    || !MetricView.ORIGIN_SYSTEM.equals(((MetricView) existing[0]).getOrigin())
                    || !Function.ORIGIN_SYSTEM.equals(current.getOrigin()) || !domain.equals(current.getDomainId())
                    || !FunctionPackage.hash(current.getFiles()).equals(metric.getFunction().getCodeHash())) {
                throw new IllegalStateException("Occupied or changed Taxis metric ID");
            }
            ids.put(view, metric.getId());
        }
        return ids;
    }
}
