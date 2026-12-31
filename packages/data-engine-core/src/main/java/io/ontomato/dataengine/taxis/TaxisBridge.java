package io.ontomato.dataengine.taxis;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.NativeActionExecutor;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.identity.AgentExecutionIdentity;
import io.ontomato.dataengine.service.identity.UserCredentials;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.util.Base64;
import java.util.Comparator;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.UUID;
import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** Receives only platform-admitted actions. The domain, caller and operation are never parameters. */
@Component
@ConditionalOnProperty(name = "taxis.domains")
public class TaxisBridge implements NativeActionExecutor {
    static final String PROJECT = "taxis_project_v1";
    static final ActionTarget PROJECT_TARGET = new ActionTarget(PROJECT, "project_id");
    static final Map<String, ActionTarget> DETAIL_TARGETS = Map.of(
            "delivery", new ActionTarget("taxis_deliverable_revision_v1", "revision_id"),
            "review", new ActionTarget("taxis_review_v1", "revision_id"),
            "evidence", new ActionTarget("taxis_evidence_v1", "evidence_id"),
            "issue", new ActionTarget("taxis_issue_v1", "issue_id"),
            "plan", new ActionTarget("taxis_plan_version_v1", "plan_id"));
    static final List<FunctionFile> FILES = List.of(new FunctionFile("main.py",
            "# ontomato-python:2\nraise RuntimeError('Requires the native Taxis executor')\n"));
    // Each command has one platform permission. Multi-project coordination requires separate
    // target checks on every peer and is deliberately outside the single-project bridge.
    static final List<String> OPERATIONS = List.of(
            "CreateProject", "BindRole", "RevokeRole", "SetMemberProfile", "SetRuntimeBinding",
            "SetAutonomy", "AskMember", "ReplyMessage", "RetryExecution", "RequestPlan", "SavePlanDraft",
            "ProposePlan", "ApprovePlan", "RejectPlan", "AcknowledgeAssignment", "StartWork",
            "RequestDraft", "SubmitDeliverable", "AcceptWork", "RequestRework", "RevokeDecision", "ReassignWork",
            "WithdrawAssignment", "DelegateWork", "ReportBlocker", "RecordFeedback", "EscalateIssue",
            "ResolveIssue", "RecordObservation", "EvaluateGoal", "CloseProject", "PauseProject",
            "ResumeProject", "TerminateProject", "ReviseGoal", "RecordReservation", "SettleReservation",
            "DefinePeriod", "RecordContribution", "ApplyCoordination");

    record Site(String domain, URI origin, String bridgeKey, String readerUrl, String readerPassword) {
        @Override public String toString() { return "Taxis domain " + domain; }
    }

    private final Map<String, Site> sites = new HashMap<>();
    private final AgentExecutionIdentity identities;
    private final UserCredentials credentials;
    private final HttpClient client = HttpClient.newBuilder().connectTimeout(Duration.ofSeconds(4)).build();

    public TaxisBridge(@Value("${taxis.domains}") String settings, AgentExecutionIdentity identities,
            UserCredentials credentials) {
        this.credentials = credentials;
        this.identities = identities;
        var config = JSON.parseObject(settings);
        var connections = new java.util.HashSet<String>();
        for (var id : config.keySet()) {
            var entry = config.getJSONObject(id);
            String domain = entry.getString("domain");
            URI origin = URI.create(entry.getString("url"));
            String key = entry.getString("bridgeKey");
            String reader = entry.getString("readerUrl");
            String password = entry.getString("readerPassword");
            if (id.isBlank() || domain == null || !domain.matches("[a-z][a-z0-9_]{0,36}")
                    || !List.of("http", "https").contains(origin.getScheme()) || origin.getHost() == null
                    || origin.getUserInfo() != null || origin.getQuery() != null || origin.getFragment() != null
                    || !origin.getPath().isEmpty() || key == null || key.length() < 32
                    || reader == null || !reader.matches("jdbc:postgresql://[^/?@]+/[a-zA-Z0-9_-]+")
                    || password == null || password.length() < 24 || !connections.add(reader + "/" + domain)
                    || sites.values().stream().anyMatch(s -> s.origin.equals(origin) && s.domain.equals(domain)))
                throw new IllegalArgumentException("Invalid or duplicate Taxis deployment");
            sites.put(id, new Site(domain, origin, key, reader, password));
        }
    }

    boolean enabled(String domain) {
        return sites.containsKey(domain);
    }

    Site site(String domain) {
        var site = sites.get(domain);
        if (site == null) throw new OwnerRefusal("TAXIS_DISABLED", "Taxis is not enabled in this domain");
        return site;
    }

    static String id(String domain, String name) {
        return UUID.nameUUIDFromBytes(("taxis:1:" + domain + ":" + name).getBytes(StandardCharsets.UTF_8)).toString();
    }

    static ActionTarget target(String operation) {
        return "CreateProject".equals(operation) ? null : PROJECT_TARGET;
    }

    @Override public boolean supports(Action action) {
        var function = action.getFunction();
        var source = function == null ? null : function.getSourceArtifact();
        if (source == null || !"taxis-native".equals(source.getString("kind"))) return false;
        var operation = source.getString("operation");
        var domain = action.getDomainId();
        return Action.ORIGIN_SYSTEM.equals(action.getOrigin()) && Function.ORIGIN_SYSTEM.equals(function.getOrigin())
            && domain != null && Function.OPERATION_WRITE.equals(function.getOperation())
            && source.getIntValue("version") == 1 && operation != null && OPERATIONS.contains(operation)
            && id(domain, operation).equals(action.getId()) && id(domain, "command:" + operation).equals(function.getId())
            && Objects.equals(domain, function.getDomainId()) && Objects.equals(target(operation), action.getTarget())
            && FunctionPackage.hash(FILES).equals(FunctionPackage.hash(function.getFiles()));
    }

    @Override public Object execute(Action action, JSONObject parameters, String lang, User user,
            ExecutionTarget target, String workflowRunId) throws Exception {
        if (!ExecutionTarget.LIVE.equals(target) || !supports(action) || user == null
                || !action.getDomainId().equals(user.getDomainId()))
            throw new OwnerRefusal("TAXIS_FORBIDDEN", "Taxis requires an admitted live domain action");
        var site = site(user.getDomainId());
        identities.requireTarget(user.getDomainId(), user.getId());
        String operation = action.getFunction().getSourceArtifact().getString("operation");
        var payload = JSON.parseObject(parameters.getString("payload"));
        if (payload == null) throw new OwnerRefusal("TAXIS_INVALID_PAYLOAD", "Expected a JSON object");
        if ("CreateProject".equals(operation) && payload.containsKey("members")) {
            var members = payload.getJSONArray("members");
            for (int i = 0; i < members.size(); i++)
                identities.requireTarget(user.getDomainId(), members.getJSONObject(i).getString("actor"));
        }
        if (payload.containsKey("actor")) identities.requireTarget(user.getDomainId(), payload.getString("actor"));
        String key = uuid(parameters.getString("command_id"));
        var command = JSONObject.of("schemaVersion", 1, "commandName", operation, "commandId", key, "payload", payload);
        if (action.getTarget() != null) {
            command.put("projectId", uuid(action.getTarget().key(parameters)));
            command.put("expectedRevision", Integer.parseInt(parameters.getString("expected_revision")));
        }
        var result = call(site, user.getId(), "/v1/commands", command);
        if (!key.equals(result.getString("commandId")) || (command.containsKey("projectId")
                && !command.getString("projectId").equals(result.getString("projectId"))))
            throw new IllegalStateException("Taxis returned a different operation");
        return result;
    }

    static String uuid(String value) {
        // The key submitted to object-scope admission must also be the exact key sent to Taxis.
        if (value == null || !value.matches("[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"))
            throw new OwnerRefusal("TAXIS_INVALID_ID", "Expected a canonical UUID");
        return value;
    }

    JSONObject catalogue(Site site) throws Exception {
        var result = call(site, null, "/v1/catalogue", null);
        if (!site.domain().equals(result.getString("domain")) || result.getIntValue("schemaVersion") != 1
                || !result.getJSONArray("commands").containsAll(OPERATIONS))
            throw new IllegalStateException("Incompatible Taxis catalogue");
        return result;
    }

    JSONObject details(User user, JSONObject query) throws Exception {
        identities.requireTarget(user.getDomainId(), user.getId());
        return call(site(user.getDomainId()), user.getId(), "/v1/details", query);
    }

    JSONObject conversations(User user, JSONObject query) throws Exception {
        identities.requireTarget(user.getDomainId(), user.getId());
        return call(site(user.getDomainId()), user.getId(), "/v1/conversations", query);
    }

    JSONObject resources(User user, JSONObject query) throws Exception {
        identities.requireTarget(user.getDomainId(), user.getId());
        return call(site(user.getDomainId()), user.getId(), "/v1/executors", query);
    }

    JSONObject myWork(User user, JSONObject query) throws Exception {
        identities.requireTarget(user.getDomainId(), user.getId());
        return call(site(user.getDomainId()), user.getId(), "/v1/my-work", query);
    }

    JSONObject projectContext(User user, JSONObject query) throws Exception {
        identities.requireTarget(user.getDomainId(), user.getId());
        return call(site(user.getDomainId()), user.getId(), "/v1/project-context", query);
    }

    String myWorkCursor(User user, JSONObject filters, JSONObject boundary) {
        var payload = JSONObject.of("v", 1, "b", myWorkBinding(user, filters), "k", boundary);
        var encoded = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(payload.toJSONString().getBytes(StandardCharsets.UTF_8));
        return encoded + "." + myWorkSignature(site(user.getDomainId()), encoded);
    }

    JSONObject readMyWorkCursor(User user, JSONObject filters, String cursor) {
        if (cursor == null || cursor.length() > 2048) throw invalidCursor();
        var parts = cursor.split("\\.", -1);
        if (parts.length != 2 || parts[0].isEmpty() || parts[1].isEmpty()) throw invalidCursor();
        var expected = myWorkSignature(site(user.getDomainId()), parts[0]).getBytes(StandardCharsets.UTF_8);
        var actual = parts[1].getBytes(StandardCharsets.UTF_8);
        if (!MessageDigest.isEqual(expected, actual)) throw invalidCursor();
        try {
            var bytes = Base64.getUrlDecoder().decode(parts[0]);
            var payload = JSON.parseObject(new String(bytes, StandardCharsets.UTF_8));
            if (payload.getIntValue("v") != 1
                    || !myWorkBinding(user, filters).equals(payload.getString("b"))
                    || !(payload.get("k") instanceof JSONObject boundary))
                throw invalidCursor();
            return boundary;
        } catch (IllegalArgumentException error) {
            throw invalidCursor();
        }
    }

    private static OwnerRefusal invalidCursor() {
        return new OwnerRefusal("TAXIS_INVALID_CURSOR", "Refresh the list before continuing");
    }

    private static String myWorkBinding(User user, JSONObject filters) {
        var kinds = filters.getJSONArray("kinds");
        var normalizedKinds = kinds == null ? ""
                : kinds.stream().map(String::valueOf).sorted(Comparator.naturalOrder())
                        .reduce((left, right) -> left + "," + right).orElse("");
        var value = String.join("\n", user.getDomainId(), user.getId(), filters.getString("bucket"),
                Objects.toString(filters.getString("projectId"), ""), normalizedKinds,
                Objects.toString(filters.getString("due"), ""));
        try {
            return java.util.HexFormat.of().formatHex(
                    MessageDigest.getInstance("SHA-256").digest(value.getBytes(StandardCharsets.UTF_8)));
        } catch (java.security.NoSuchAlgorithmException error) {
            throw new IllegalStateException(error);
        }
    }

    private static String myWorkSignature(Site site, String payload) {
        try {
            var mac = Mac.getInstance("HmacSHA256");
            mac.init(new SecretKeySpec(site.bridgeKey().getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
            return Base64.getUrlEncoder().withoutPadding()
                    .encodeToString(mac.doFinal(payload.getBytes(StandardCharsets.UTF_8)));
        } catch (java.security.GeneralSecurityException error) {
            throw new IllegalStateException(error);
        }
    }

    JSONObject manage(User user, JSONObject command) throws Exception {
        var site = site(user.getDomainId());
        var adapter = command.getString("adapter");
        String executionKey = null;
        // Only a live domain administrator can save a delegation. Discovery uses the
        // viewer's platform APIs and never provisions a background credential.
        if ("save".equals(command.getString("op")) &&
                ("builtin:ontoplato".equals(adapter) || "builtin:praxis".equals(adapter))) {
            var actor = command.getString("executionActor");
            if (actor == null || actor.isBlank() || actor.length() > 128 || !actor.equals(actor.trim()))
                throw new OwnerRefusal("TAXIS_INVALID_EXECUTOR", "Select a domain member");
            if (command.getBooleanValue("enabled")) {
                if (command.getJSONArray("projectIds") == null || command.getJSONArray("projectIds").isEmpty())
                    throw new OwnerRefusal("TAXIS_PROJECT_REQUIRED", "Grant at least one project");
                var member = identities.requireTarget(user.getDomainId(), actor);
                credentials.prepareForExecutionSetting(member);
                executionKey = credentials.forOwner(user.getDomainId(), actor);
            }
        }
        return call(site, user.getId(), "/v1/admin/executors", command, user.getDomainId(), executionKey);
    }

    private JSONObject call(Site site, String actor, String path, JSONObject command) throws Exception {
        return call(site, actor, path, command, null, null);
    }

    private JSONObject call(Site site, String actor, String path, JSONObject command,
            String platformDomain, String executionKey) throws Exception {
        var builder = HttpRequest.newBuilder(site.origin().resolve(path))
                .timeout(Duration.ofSeconds(15)).header("Authorization", "Bearer " + site.bridgeKey())
                .header("X-Taxis-Domain", site.domain());
        if ("/v1/admin/executors".equals(path)) builder.header("X-Taxis-Admin", "true");
        if (executionKey != null) builder.header("X-Taxis-Execution-Key", executionKey)
                .header("X-Taxis-Platform-Domain", platformDomain);
        if (command != null) builder.header("X-Taxis-Actor", actor).header("Content-Type", "application/json")
                .POST(HttpRequest.BodyPublishers.ofString(command.toJSONString()));
        var response = client.send(builder.build(), HttpResponse.BodyHandlers.ofString());
        if (response.statusCode() >= 400 && response.statusCode() < 500) {
            String code = JSON.parseObject(response.body()).getString("code");
            if (code != null && code.matches("[A-Z_]{1,64}"))
                throw new OwnerRefusal("TAXIS_" + code, "Taxis rejected the command (" + code + ")");
        }
        if (response.statusCode() != 200) throw new IllegalStateException("Taxis service unavailable");
        return JSON.parseObject(response.body());
    }
}
