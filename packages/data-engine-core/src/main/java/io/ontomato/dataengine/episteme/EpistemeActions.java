package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.bean.action.ActionTarget;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.NativeActionExecutor;
import io.ontomato.dataengine.service.OwnerRefusal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.UUID;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.TransactionDefinition;
import org.springframework.transaction.support.TransactionTemplate;

/** The knowledge package's only fact writer; normal Action admission precedes every invocation. */
@Component
public class EpistemeActions implements NativeActionExecutor {
    public static final List<String> OPERATIONS = List.of("save-space", "register", "update-document", "submit-parsed", "submit-extracted", "index", "review", "publish", "offline", "save-term", "feedback", "save-qa", "review-qa", "save-article", "save-evaluation", "save-evaluation-run", "review-feedback", "save-proposal", "review-proposal", "apply-schema-proposal", "adopt-proposal", "adopt-claim", "save-source", "save-source-item", "save-subscription", "ack-change");
    private static final List<FunctionFile> FILES = List.of(new FunctionFile("main.py", "# ontomato-python:2\nraise RuntimeError('This system Action requires the Episteme native executor')\n"));
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transaction;
    private final TransactionTemplate failureTransaction;
    private final ActionDao actions;
    private final FunctionDao functions;
    private final AdminService ontology;
    private final EpistemeAuthority authority;
    private final EpistemeReadService reads;
    private final EpistemeExtraction extraction;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeEvolution evolution;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeParser parser;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeKnowledgeOperations knowledgeOperations;
    @org.springframework.beans.factory.annotation.Autowired private LangService langService;

    public EpistemeActions(JdbcTemplate jdbc, PlatformTransactionManager transactions, ActionDao actions, FunctionDao functions, AdminService ontology, EpistemeAuthority authority, EpistemeReadService reads, EpistemeExtraction extraction) {
        this.jdbc = jdbc;
        this.transaction = new TransactionTemplate(transactions);
        this.failureTransaction = new TransactionTemplate(transactions);
        this.failureTransaction.setPropagationBehavior(TransactionDefinition.PROPAGATION_REQUIRES_NEW);
        this.actions = actions; this.functions = functions; this.ontology = ontology; this.authority = authority;
        this.reads = reads;
        this.extraction = extraction;
    }

    void setLangService(LangService langService) {
        this.langService = langService;
    }

    void setParser(EpistemeParser parser) {
        this.parser = parser;
    }

    public Action findAction(String id) {
        var row = actions.queryById(id);
        if (row == null) return null;
        var action = (Action) row[0];
        action.setFunction(functions.queryById((String) row[1]));
        return action;
    }

    public static String actionId(String domain, String operation) {
        return UUID.nameUUIDFromBytes(("episteme:1:" + domain + ":" + operation).getBytes(StandardCharsets.UTF_8)).toString();
    }

    /** Outcome of reconciling Episteme native actions for one domain. */
    public record ReconcileResult(Map<String, String> ids, List<String> created, List<String> updated) {
        public boolean changed() {
            return !created.isEmpty() || !updated.isEmpty();
        }
    }

    public Map<String, String> install(User user) {
        return reconcile(user.getDomainId(), user.getId()).ids();
    }

    /**
     * Reconciles all enabled Episteme native actions for {@code domainId} using the same definition as
     * {@link #install(User)}, writing nothing when an existing action already matches.
     */
    public ReconcileResult reconcile(String domainId, String actorUserId) {
        var ids = new LinkedHashMap<String, String>();
        var created = new ArrayList<String>();
        var updated = new ArrayList<String>();
        var expectedWriteClasses = new ArrayList<>(EpistemeSchema.TABLES.keySet());
        for (String operation : OPERATIONS) {
            if (knowledgeOperations != null && !knowledgeOperations.available(operation)) continue;
            var id = actionId(domainId, operation);
            String expectedName = "致知·" + EpistemeLabels.operation(operation);
            String expectedDesc = "致知知识库：" + EpistemeLabels.operation(operation);
            var previous = findAction(id);
            if (previous != null) {
                if (!supports(previous)) throw new IllegalArgumentException("Episteme Action ID is already in use");
                if (!matchesInstalledAction(previous, expectedName, expectedDesc, expectedWriteClasses)) {
                    previous.setName(expectedName);
                    previous.setDescription(expectedDesc);
                    previous.getFunction().setName(expectedName);
                    previous.getFunction().setDescription(expectedDesc);
                    if (previous.getFunction().getParameters() != null) {
                        previous.getFunction().getParameters().forEach(
                                parameter -> parameter.setDescription(EpistemeLabels.field(parameter.getName())));
                    }
                    previous.getFunction().setFrozenWriteClasses(new ArrayList<>(expectedWriteClasses));
                    actions.saveDraft(previous, "zh-CN");
                    updated.add(operation);
                }
                ids.put(operation, id);
                continue;
            }
            var function = new Function();
            function.setId(UUID.nameUUIDFromBytes((id + ":function").getBytes(StandardCharsets.UTF_8)).toString());
            function.setDomainId(domainId); function.setName(expectedName);
            function.setDescription(expectedDesc); function.setOrigin(Function.ORIGIN_SYSTEM);
            function.setOperation(Function.OPERATION_WRITE); function.setFiles(FILES);
            function.setCodeHash(FunctionPackage.hash(FILES)); function.setExplanationVersion(Function.EXPLANATION_VERSION);
            function.setCodeSegments(JSONArray.of(JSONObject.of("kind", "UPDATE_OBJECT", "className", "episteme_document")));
            function.setFrozenWriteClasses(new ArrayList<>(expectedWriteClasses));
            function.setSourceArtifact(JSONObject.of("kind", "episteme-native", "version", 1, "operation", operation));
            function.setCreatedBy(actorUserId);
            var parameters = new ArrayList<Parameter>();
            var parameterNames = new ArrayList<>(List.of("document_id", "payload", "idempotency_key"));
            if (List.of("adopt-claim", "adopt-proposal", "apply-schema-proposal").contains(operation)) parameterNames.add("decision");
            for (String name : parameterNames) {
                var parameter = new Parameter(); parameter.setName(name); parameter.setType(Parameter.TYPE_STRING);
                parameter.setValue(""); parameter.setDescription(EpistemeLabels.field(name)); parameters.add(parameter);
            }
            function.setParameters(parameters);
            var action = new Action(); action.setId(id); action.setDomainId(domainId);
            action.setName(function.getName()); action.setDescription(function.getDescription()); action.setFunction(function);
            action.setOrigin(Action.ORIGIN_SYSTEM); action.setStatus(Action.STATUS_PUBLISHED); action.setAdopted(true);
            action.setApprovalMode(Action.APPROVAL_AUTO); action.setCreatedBy(actorUserId); action.setReviewedBy(actorUserId);
            if (Set.of("update-document", "submit-parsed", "submit-extracted", "index", "review", "publish", "offline").contains(operation))
                action.setTarget(new ActionTarget("episteme_document", "document_id"));
            actions.saveDraft(action, "zh-CN");
            created.add(operation);
            ids.put(operation, id);
        }
        return new ReconcileResult(Map.copyOf(ids), List.copyOf(created), List.copyOf(updated));
    }

    private static boolean matchesInstalledAction(
            Action previous, String expectedName, String expectedDesc, List<String> expectedWriteClasses) {
        Function function = previous.getFunction();
        if (function == null) return false;
        if (!Objects.equals(expectedName, previous.getName())
                || !Objects.equals(expectedDesc, previous.getDescription())
                || !Objects.equals(expectedName, function.getName())
                || !Objects.equals(expectedDesc, function.getDescription())) {
            return false;
        }
        List<String> currentWriteClasses = function.getFrozenWriteClasses();
        if (currentWriteClasses == null
                || !new LinkedHashSet<>(currentWriteClasses).equals(new LinkedHashSet<>(expectedWriteClasses))) {
            return false;
        }
        if (function.getParameters() != null) {
            for (Parameter parameter : function.getParameters()) {
                if (!Objects.equals(EpistemeLabels.field(parameter.getName()), parameter.getDescription())) {
                    return false;
                }
            }
        }
        return true;
    }

    @Override public boolean supports(Action action) {
        var function = action.getFunction();
        var source = function == null ? null : function.getSourceArtifact();
        if (source == null || !Action.ORIGIN_SYSTEM.equals(action.getOrigin()) || !"episteme-native".equals(source.getString("kind"))) return false;
        String operation = source.getString("operation");
        return OPERATIONS.contains(operation) && actionId(action.getDomainId(), operation).equals(action.getId())
            && FunctionPackage.hash(FILES).equals(FunctionPackage.hash(function.getFiles()));
    }

    @Override public Object executeAdmitted(Action action, JSONObject parameters, String lang, User user, ExecutionTarget target,
            io.ontomato.dataengine.service.authorization.AuthorizationService.ActionPath path) {
        String operation = action.getFunction().getSourceArtifact().getString("operation");
        var input = JSON.parseObject(parameters.getString("payload"));
        if ("submit-extracted".equals(operation) && input != null && input.getBooleanValue("reextract")) {
            if (!(path instanceof io.ontomato.dataengine.service.authorization.AuthorizationService.WorkflowStep step)
                || !EpistemeWorkflow.id(user.getDomainId()).equals(step.workflowId()) || step.stepNo() != 2)
                throw new IllegalArgumentException("Re-extraction requires the document ingestion workflow");
        }
        if (List.of("adopt-claim", "adopt-proposal", "apply-schema-proposal").contains(operation)) {
            if (!(path instanceof io.ontomato.dataengine.service.authorization.AuthorizationService.WorkflowStep step)
                || !EpistemeWorkflow.extensionId(user.getDomainId(), operation).equals(step.workflowId()) || step.stepNo() != 1)
                throw new IllegalArgumentException("The independent knowledge approval workflow is required");
            String decision = parameters.getString("decision");
            if ("rejected".equals(decision)) return JSONObject.of("state", "rejected");
            if (!"approved".equals(decision)) throw new IllegalArgumentException("An approved human decision is required");
        }
        return execute(action, parameters, lang, user, target,
            path instanceof io.ontomato.dataengine.service.authorization.AuthorizationService.WorkflowStep step ? step.runId() : null);
    }

    @Override public Object execute(Action action, JSONObject parameters, String lang, User user, ExecutionTarget target, String workflowRunId) {
        if (target.testing()) throw new IllegalArgumentException("Episteme native Actions require the live knowledge data source");
        String operation = action.getFunction().getSourceArtifact().getString("operation");
        String key = required(parameters, "idempotency_key");
        String payload = required(parameters, "payload");
        JSONObject body = JSON.parseObject(payload);
        if (body == null) throw new IllegalArgumentException("payload must be a JSON object");
        if ("submit-extracted".equals(operation) && body.getBooleanValue("reextract") && (workflowRunId == null || !body.getBooleanValue("extract")))
            throw new IllegalArgumentException("Re-extraction requires tracked server extraction");
        if (List.of("adopt-claim", "adopt-proposal", "apply-schema-proposal").contains(operation) && workflowRunId == null)
            throw new IllegalArgumentException("This operation requires its independent approval workflow");
        if (workflowRunId != null) body.put("run_ref", workflowRunId);
        String document = parameters.getString("document_id");
        if (action.getTarget() != null && !required(body, "document_id").equals(document)) throw new IllegalArgumentException("Action target does not match payload");
        String receipt = digest(user.getId() + "\n" + operation + "\n" + key);
        String hash = digest(payload);
        String domain = user.getDomainId();
        if (action.getTarget() != null) authority.require(user, "episteme_document", document);
        if (Set.of("register", "save-term", "feedback").contains(operation)) authority.require(user, "episteme_space", required(body, "space_id"));
        if ("register".equals(operation) && body.getString("document_id") != null)
            authority.require(user, "episteme_document", body.getString("document_id"));
        boolean ingestionStep = ("submit-parsed".equals(operation) && !body.getBooleanValue("queue_only"))
            || "submit-extracted".equals(operation)
            || "index".equals(operation);
        boolean[] stepEntered = { false };
        try {
            return transaction.execute(status -> {
                jdbc.queryForObject("SELECT pg_advisory_xact_lock(hashtext(?))", Object.class, domain + receipt);
                var found = jdbc.queryForList("SELECT request_hash,result FROM " + table(domain, "receipt") + " WHERE id=?", receipt);
                if (!found.isEmpty()) {
                    if (!hash.equals(found.getFirst().get("request_hash"))) throw new IllegalArgumentException("Idempotency key was reused for different input");
                    return JSON.parseObject((String) found.getFirst().get("result"));
                }
                stepEntered[0] = true;
                var previousRefs = evolution != null && body.getString("document_id") != null && "review".equals(operation)
                    ? evolution.objectRefs(domain, body.getString("document_id")) : List.<Map<String, Object>>of();
                Object result = switch (operation) {
                    case "save-space" -> saveSpace(domain, body, user);
                    case "register" -> register(domain, body, user, lang);
                    case "update-document" -> updateDocument(domain, body, user, lang);
                    case "submit-parsed" -> parsed(domain, body, user, lang);
                    case "submit-extracted" -> body.getBooleanValue("extract") ? extractVersion(domain, body, user) : extracted(domain, body, user);
                    case "index" -> index(domain, body, user);
                    case "review" -> review(domain, body, user);
                    case "publish", "offline" -> lifecycle(domain, body, operation, workflowRunId != null, user, lang);
                    case "save-term" -> saveTerm(domain, body, user);
                    case "feedback" -> feedback(domain, body, user);
                    default -> EpistemeEvolution.OPERATIONS.contains(operation) ? evolution.execute(operation, body, user) : knowledgeOperations.execute(operation, body, user);
                };
                if (evolution != null && body.getString("document_id") != null && Set.of("update-document", "review").contains(operation))
                    evolution.recordChange(user, body.getString("document_id"), operation, previousRefs);
                jdbc.update("INSERT INTO " + table(domain, "receipt") + " (id,request_hash,result) VALUES (?,?,?)", receipt, hash, JSON.toJSONString(result));
                return result;
            });
        } catch (RuntimeException error) {
            if (ingestionStep && stepEntered[0])
                recordVersionFailure(domain, body.getString("document_id"), body.getString("version_id"),
                    error instanceof OwnerRefusal refusal ? refusal.code() : "EPISTEME_PROCESSING_FAILED");
            throw error;
        }
    }

    private void recordVersionFailure(String domain, String documentId, String versionId, String errorCode) {
        failureTransaction.executeWithoutResult(status ->
            jdbc.update("UPDATE " + table(domain, "version")
                + " SET processing_state='failed',processing_error_code=? WHERE id=? AND document_id=? AND processing_state<>'indexed'",
                errorCode, versionId, documentId));
    }

    private OwnerRefusal refusal(String lang, String code) {
        return new OwnerRefusal(code, langService.get(lang, "Episteme.errors." + code));
    }

    private Object saveSpace(String domain, JSONObject body, User user) {
        String id = body.getString("id"); if (id == null) id = UUID.randomUUID().toString();
        var rows = jdbc.queryForList("SELECT owner_id FROM " + table(domain, "space") + " WHERE id=? FOR UPDATE", id);
        if (!rows.isEmpty() && !user.getId().equals(rows.getFirst().get("owner_id"))) throw new IllegalArgumentException("Only the space owner may update its metadata");
        var row = JSONObject.of("id", id, "title", required(body, "title"), "owner_id", user.getId(), "labels", JSON.toJSONString(body.getOrDefault("labels", List.of())), "state", "active");
        if (rows.isEmpty()) insert(domain, "space", row);
        else {
            jdbc.update("UPDATE " + table(domain, "space") + " SET title=?,labels=? WHERE id=?", row.getString("title"), row.getString("labels"), id);
            for (var document : jdbc.queryForList("SELECT id,labels FROM " + table(domain, "document") + " WHERE space_id=? FOR UPDATE", id)) {
                var labels = new java.util.LinkedHashSet<>(JSON.parseArray((String) document.get("labels"), String.class));
                labels.addAll(JSON.parseArray(row.getString("labels"), String.class));
                String inherited = JSON.toJSONString(labels);
                jdbc.update("UPDATE " + table(domain, "document") + " SET labels=?,revision=revision+1 WHERE id=?", inherited, document.get("id"));
                for (String kind : List.of("passage", "mention", "assertion", "extraction", "feedback"))
                    jdbc.update("UPDATE " + table(domain, kind) + " SET labels=? WHERE document_id=?", inherited, document.get("id"));
            }
        }
        return row;
    }

    private Object register(String domain, JSONObject body, User user, String lang) {
        String space = required(body, "space_id"); var spaceRecord = one(domain, "space", space);
        for (String key : List.of("effective_from", "effective_to", "review_at")) {
            String date = body.getString(key); if (date != null && !date.isBlank()) Instant.parse(date);
        }
        validateDates(body, lang);
        byte[] bytes = Base64.getDecoder().decode(required(body, "bytes"));
        if (bytes.length > 48 * 1024 * 1024) throw refusal(lang, "EPISTEME_FILE_TOO_LARGE");
        String hash = digest(bytes);
        String documentId = body.getString("document_id");
        jdbc.queryForObject("SELECT pg_advisory_xact_lock(hashtext(?))", Object.class, domain + space + hash);
        if ((documentId == null || documentId.isBlank()) && !body.getBooleanValue("independent_document")) {
            var duplicates = jdbc.queryForList("SELECT v.id,v.document_id FROM " + table(domain, "version") + " v JOIN " + table(domain, "document")
                + " d ON d.id=v.document_id WHERE d.space_id=? AND v.file_hash=?", space, hash);
            for (var candidate : duplicates) {
                try { authority.require(user, "episteme_document", (String) candidate.get("document_id")); }
                catch (org.springframework.web.server.ResponseStatusException denied) {
                    if (denied.getStatusCode().value() == 403 || denied.getStatusCode().value() == 404) continue;
                    throw denied;
                }
                return JSONObject.of("document_id", candidate.get("document_id"), "version_id", candidate.get("id"), "duplicate", true);
            }
        }
        if (documentId == null || documentId.isBlank()) documentId = UUID.randomUUID().toString();
        jdbc.queryForObject("SELECT pg_advisory_xact_lock(hashtext(?))", Object.class, domain + documentId);
        var docs = jdbc.queryForList("SELECT * FROM " + table(domain, "document") + " WHERE id=? FOR UPDATE", documentId);
        String now = Instant.now().toString();
        boolean existingDocument = !docs.isEmpty();
        if (!existingDocument) {
            var inherited = new java.util.LinkedHashSet<String>();
            if (spaceRecord.get("labels") instanceof String labels) inherited.addAll(JSON.parseArray(labels, String.class));
            if (body.getJSONArray("labels") != null) inherited.addAll(body.getList("labels", String.class));
            String owner = body.getString("owner_id"); if (owner == null || owner.isBlank()) owner = user.getId();
            authority.requireMember(user, owner);
            insert(domain, "document", JSONObject.of("id", documentId, "space_id", space, "title", required(body, "title"),
                "document_type", body.getString("document_type"), "owner_id", owner, "labels", JSON.toJSONString(inherited),
                "state", "draft", "revision", 0, "effective_from", body.getString("effective_from"), "effective_to", body.getString("effective_to"),
                "review_at", body.getString("review_at"), "updated_at", now));
        } else if (!space.equals(docs.getFirst().get("space_id"))) throw new IllegalArgumentException("Document belongs to a different space");
        var duplicate = jdbc.queryForList("SELECT * FROM " + table(domain, "version") + " WHERE document_id=? AND file_hash=?", documentId, hash);
        if (!duplicate.isEmpty()) return JSONObject.of("document_id", documentId, "version_id", duplicate.getFirst().get("id"), "duplicate", true);
        String version = UUID.randomUUID().toString();
        Integer number = jdbc.queryForObject("SELECT COALESCE(MAX(version_no),0)+1 FROM " + table(domain, "version") + " WHERE document_id=?", Integer.class, documentId);
        jdbc.update("INSERT INTO " + table(domain, "media") + " (id,bytes) VALUES (?,?)", version, bytes);
        insert(domain, "version", JSONObject.of("id", version, "document_id", documentId, "filename", required(body, "filename"), "mime", body.getString("mime"),
            "file_hash", hash, "media_ref", version, "version_no", number, "parse_revision", 0, "processing_state", "registered", "state", "draft", "created_by", user.getId(), "created_at", now));
        if (existingDocument) {
            jdbc.update("UPDATE " + table(domain, "document") + " SET \"updated_at\"=? WHERE id=?", now, documentId);
        }
        return JSONObject.of("document_id", documentId, "version_id", version, "file_hash", hash, "duplicate", false);
    }

    private Object updateDocument(String domain, JSONObject body, User user, String lang) {
        String id = required(body, "document_id"); var original = one(domain, "document", id);
        int revision = body.getIntValue("revision");
        var updates = new java.util.LinkedHashMap<String, Object>();
        for (String field : List.of("title", "document_type", "owner_id", "effective_from", "effective_to", "review_at")) {
            if (!body.containsKey(field)) continue;
            if (Set.of("effective_from", "effective_to", "review_at").contains(field) && body.get(field) != null) Instant.parse(body.getString(field));
            updates.put(field, body.get(field));
        }
        if (updates.get("owner_id") instanceof String owner) authority.requireMember(user, owner);
        var merged = new JSONObject(original); merged.putAll(updates); validateDates(merged, lang);
        if (body.containsKey("labels")) {
            var space = one(domain, "space", (String) original.get("space_id"));
            var labels = new java.util.LinkedHashSet<>(body.getList("labels", String.class));
            if (space.get("labels") instanceof String inherited) labels.addAll(JSON.parseArray(inherited, String.class));
            updates.put("labels", JSON.toJSONString(labels));
        }
        updates.put("updated_at", Instant.now().toString());
        var values = new ArrayList<Object>(updates.values()); values.add(id); values.add(revision);
        String fields = updates.isEmpty() ? "" : String.join(",", updates.keySet().stream().map(field -> '"' + field + "\"=?").toList()) + ",";
        if (jdbc.update("UPDATE " + table(domain, "document") + " SET " + fields + "revision=revision+1 WHERE id=? AND revision=?", values.toArray()) != 1)
            throw refusal(lang, "EPISTEME_DOCUMENT_REVISION_CHANGED");
        if (updates.containsKey("labels")) for (String kind : List.of("passage", "mention", "assertion", "extraction", "feedback"))
            jdbc.update("UPDATE " + table(domain, kind) + " SET labels=? WHERE document_id=?", updates.get("labels"), id);
        return JSONObject.of("document_id", id, "revision", revision + 1);
    }

    private Map<String, Object> lockVersion(String domain, String document, String version) {
        var versions = jdbc.queryForList("SELECT * FROM " + table(domain, "version") + " WHERE id=? AND document_id=? FOR UPDATE", version, document);
        if (versions.isEmpty()) throw new IllegalArgumentException("Version belongs to another document");
        return versions.getFirst();
    }

    private Object parsed(String domain, JSONObject body, User user, String lang) {
        String document = required(body, "document_id"), version = required(body, "version_id");
        var ver = lockVersion(domain, document, version);
        if (body.getBooleanValue("queue_only")) {
            jdbc.update("UPDATE " + table(domain, "version")
                + " SET run_ref=?,processing_state=CASE WHEN processing_state='failed' THEN 'registered' ELSE processing_state END,"
                + "processing_error_code=CASE WHEN processing_state='failed' THEN NULL ELSE processing_error_code END WHERE id=?",
                required(body, "run_ref"), version);
            return JSONObject.of("version_id", version, "run_ref", body.getString("run_ref"));
        }
        int revision = body.getIntValue("parse_revision");
        if (body.getBooleanValue("parse_source")) {
            int current = ((Number) ver.get("parse_revision")).intValue();
            if (current > 0) {
                int count = jdbc.queryForObject("SELECT COUNT(*) FROM " + table(domain, "passage") + " WHERE version_id=? AND parse_revision=?", Integer.class, version, current);
                return JSONObject.of("version_id", version, "passages", count);
            }
            parser.populate(user, body, lang);
        }
        if (revision <= ((Number) ver.get("parse_revision")).intValue()) throw new IllegalArgumentException("Parse revision must advance");
        var doc = one(domain, "document", document);
        var rows = body.getJSONArray("passages");
        if (rows == null || rows.isEmpty() || rows.size() > 100000) throw new IllegalArgumentException("Invalid passage collection");
        int ordinal = 0;
        for (Object item : rows) {
            var row = JSONObject.from(item); String text = required(row, "text");
            insert(domain, "passage", JSONObject.of("id", required(row, "id"), "space_id", doc.get("space_id"), "document_id", document, "version_id", version,
                "parse_revision", revision, "ordinal", ordinal++, "text", text, "content_hash", digest(text), "heading_path", JSON.toJSONString(row.getOrDefault("heading_path", List.of())),
                "location", JSON.toJSONString(row.get("location")), "lineage_id", row.getString("lineage_id"), "kind", row.getOrDefault("kind", "text"), "structure_json", JSON.toJSONString(row.get("structure")),
                "image_ref", body.getBooleanValue("parse_source") ? row.getString("image_ref") : null,
                "image_mime", body.getBooleanValue("parse_source") ? row.getString("image_mime") : null,
                "description_state", body.getBooleanValue("parse_source") ? row.getString("description_state") : null,
                "labels", doc.get("labels")));
        }
        if (doc.get("current_version_id") != null && !version.equals(doc.get("current_version_id"))) {
            var previous = passageRows(domain, String.valueOf(doc.get("current_version_id")), ((Number) doc.get("current_parse_revision")).intValue());
            var current = passageRows(domain, version, revision);
            for (var match : EpistemeLineage.match(previous, current))
                jdbc.update("UPDATE " + table(domain, "passage") + " SET lineage_id=? WHERE id=?", match.before().get("lineage_id"), match.after().get("id"));
        }
        jdbc.update("UPDATE " + table(domain, "version") + " SET parse_revision=?,parser_version=?,processing_state='parsed',processing_error_code=NULL,run_ref=? WHERE id=?",
            revision, required(body, "parser_version"), required(body, "run_ref"), version);
        return JSONObject.of("version_id", version, "passages", rows.size());
    }

    private Object extractVersion(String domain, JSONObject body, User user) {
        String version = required(body, "version_id");
        var current = lockVersion(domain, required(body, "document_id"), version);
        String state = (String) current.get("processing_state");
        boolean reextract = body.getBooleanValue("reextract");
        if (!reextract && ("extracted".equals(state) || "indexed".equals(state))) return JSONObject.of("version_id", version, "duplicate", true);
        var document = one(domain, "document", required(body, "document_id"));
        if (reextract) {
            if (!"active".equals(document.get("state")) || !version.equals(document.get("current_version_id")) || !Set.of("indexed", "extracted").contains(state))
                throw new IllegalArgumentException("Re-extraction requires the active indexed version");
            String expected = required(body, "model_hash");
            String snapshot = evolution.snapshot(domain);
            if (!expected.equals(digest(JSON.parseObject(snapshot).toJSONString(com.alibaba.fastjson2.JSONWriter.Feature.MapSortField))))
                throw new IllegalArgumentException("The ontology changed; reload the re-extraction plan");
            if (snapshot.equals(current.get("model_snapshot"))) return JSONObject.of("version_id", version, "duplicate", true);
            var access = authority.access(user);
            var condition = EpistemeReadService.and(EpistemeReadService.eq("version_id", version), EpistemeReadService.eq("parse_revision", current.get("parse_revision")));
            var passages = reads.query(access, "passage", condition, 10000);
            int total = jdbc.queryForObject("SELECT COUNT(*) FROM " + table(domain, "passage") + " WHERE version_id=? AND parse_revision=?", Integer.class, version, current.get("parse_revision"));
            if (total != passages.size()) throw new IllegalArgumentException("Re-extraction requires access to all current passages");
            for (String kind : List.of("mention", "assertion")) {
                var visible = reads.query(access, kind, EpistemeReadService.eq("document_id", document.get("id")), 10000);
                int records = jdbc.queryForObject("SELECT COUNT(*) FROM " + table(domain, kind) + " WHERE document_id=?", Integer.class, document.get("id"));
                if (records != visible.size()) throw new IllegalArgumentException("Re-extraction requires access to all extraction records");
            }
        } else if (!"parsed".equals(state)) throw new IllegalArgumentException("Version is not ready to extract");
        String snapshot = evolution == null ? null : evolution.snapshot(domain);
        var output = extraction.extract(user, body);
        if (evolution != null && !Objects.equals(snapshot, evolution.snapshot(domain)))
            throw new IllegalArgumentException("The ontology changed during extraction; retry with the current model");
        if (reextract) {
            // Keep human decisions and adopted facts; replace only machine candidates after successful extraction.
            String scope = " AND passage_id IN (SELECT id FROM " + table(domain, "passage") + " WHERE version_id=? AND parse_revision=?)";
            jdbc.update("DELETE FROM " + table(domain, "assertion") + " WHERE document_id=? AND state IN ('proposed','conflict')" + scope, body.getString("document_id"), version, current.get("parse_revision"));
            jdbc.update("DELETE FROM " + table(domain, "mention") + " WHERE document_id=? AND (state='proposed' OR confirmed_by LIKE 'automatic:%')" + scope, body.getString("document_id"), version, current.get("parse_revision"));
        }
        output.put("reextract", reextract);
        var result = extracted(domain, output, user);
        jdbc.update("UPDATE " + table(domain, "version") + " SET processing_state='extracted',processing_error_code=NULL,model_snapshot=?,run_ref=? WHERE id=?",
            snapshot, body.getString("run_ref"), version);
        if (reextract) evolution.recordChange(user, body.getString("document_id"), "reextract");
        return result;
    }

    private Object extracted(String domain, JSONObject body, User user) {
        String document = required(body, "document_id"); var doc = one(domain, "document", document);
        var mentions = body.getJSONArray("mentions"); var assertions = body.getJSONArray("assertions");
        if (mentions == null) mentions = new JSONArray(); if (assertions == null) assertions = new JSONArray();
        if (mentions.size() + assertions.size() > 100000) throw new IllegalArgumentException("Too many extraction records");
        for (Object value : mentions) {
            var item = JSONObject.from(value); var passage = one(domain, "passage", required(item, "passage_id"));
            if (!document.equals(passage.get("document_id")) || !domain.equals(required(item, "target_domain"))) throw new IllegalArgumentException("Invalid mention scope");
            int start = item.getIntValue("start_offset"), end = item.getIntValue("end_offset"); String text = (String) passage.get("text");
            if (start < 0 || end <= start || end > text.length() || !text.substring(start, end).equals(required(item, "quote"))) throw new IllegalArgumentException("Mention has no matching source span");
            item.remove("quote"); item.put("document_id", document); item.put("labels", doc.get("labels")); item.put("state", "proposed");
            validatePredicate(domain, required(item, "target_class"), item.getString("property_name"));
            authority.requireProperty(user, required(item, "target_class"), item.getString("property_name"));
            authority.require(user, required(item, "target_class"), required(item, "target_id"));
            double confidence = item.getDoubleValue("confidence");
            if (!Double.isFinite(confidence) || confidence < 0 || confidence > 1) throw new IllegalArgumentException("Invalid confidence");
            if (confidence >= 0.99) { item.put("state", "confirmed"); item.put("confirmed_by", "automatic:" + user.getId()); }
            if (body.getBooleanValue("reextract") && jdbc.queryForObject("SELECT COUNT(*) FROM " + table(domain, "mention")
                + " WHERE passage_id=? AND target_class=? AND target_id=? AND start_offset=? AND end_offset=? AND state IN ('confirmed','rejected')", Integer.class,
                item.get("passage_id"), item.get("target_class"), item.get("target_id"), start, end) > 0) continue;
            insert(domain, "mention", item);
            updateBusinessReference(domain, item.getString("id"));
        }
        for (Object value : assertions) {
            var item = JSONObject.from(value); var passage = one(domain, "passage", required(item, "passage_id"));
            if (!document.equals(passage.get("document_id"))) throw new IllegalArgumentException("Invalid assertion evidence");
            if (item.getString("object_id") != null) {
                authority.requireRelationship(user, required(item, "subject_class"), required(item, "predicate"));
                var relationships = (Map<?, ?>) ontology.getJSONRule(domain).get("relationship_rule");
                var relation = relationships == null ? null : relationships.get(required(item, "predicate"));
                if (relation == null) throw new IllegalArgumentException("Unknown assertion relationship");
                var definition = JSONObject.from(relation);
                if (!required(item, "subject_class").equals(definition.getString("fromclass"))
                    || !required(item, "object_class").equals(definition.getString("toclass"))) throw new IllegalArgumentException("Relationship endpoint types do not match");
                authority.require(user, required(item, "object_class"), required(item, "object_id"));
            } else {
                authority.requireProperty(user, required(item, "subject_class"), required(item, "predicate"));
                var property = validatePredicate(domain, required(item, "subject_class"), required(item, "predicate"));
                Object asserted = JSON.parse(required(item, "value_json"));
                String type = property.getString("type");
                if (asserted instanceof String text && Set.of("int", "long", "double", "float", "number", "decimal").contains(type)
                    && text.matches("-?(?:0|[1-9][0-9]*)(?:\\.[0-9]+)?")) {
                    asserted = new java.math.BigDecimal(text);
                    item.put("value_json", JSON.toJSONString(asserted));
                }
                if (asserted != null && Set.of("int", "long", "double", "float", "number", "decimal").contains(type) && !(asserted instanceof Number))
                    throw new IllegalArgumentException("Assertion value is not numeric");
                if (asserted != null && Set.of("varchar", "text", "string").contains(type) && !(asserted instanceof String))
                    throw new IllegalArgumentException("Assertion value is not text");
                if (asserted instanceof Number number && !Double.isFinite(number.doubleValue())) throw new IllegalArgumentException("Non-finite assertion value");
            }
            authority.require(user, required(item, "subject_class"), required(item, "subject_id"));
            double confidence = item.getDoubleValue("confidence");
            if (!Double.isFinite(confidence) || confidence < 0 || confidence > 1) throw new IllegalArgumentException("Invalid confidence");
            item.put("document_id", document); item.put("labels", doc.get("labels")); item.put("state", "proposed");
            item.put("run_ref", body.getString("run_ref"));
            if (reads.propertyConflict(authority.access(user), item)) item.put("state", "conflict");
            if (body.getBooleanValue("reextract") && jdbc.queryForObject("SELECT COUNT(*) FROM " + table(domain, "assertion")
                + " WHERE passage_id=? AND subject_class=? AND subject_id=? AND predicate=? AND value_json IS NOT DISTINCT FROM ?"
                + " AND object_class IS NOT DISTINCT FROM ? AND object_id IS NOT DISTINCT FROM ? AND state IN ('confirmed','applied','rejected')", Integer.class,
                item.get("passage_id"), item.get("subject_class"), item.get("subject_id"), item.get("predicate"), item.get("value_json"), item.get("object_class"), item.get("object_id")) > 0) continue;
            insert(domain, "assertion", item);
        }
        var traces = body.getJSONArray("traces");
        if (traces != null) for (Object trace : traces) insert(domain, "extraction", JSONObject.from(trace));
        return JSONObject.of("mentions", mentions.size(), "assertions", assertions.size(), "run_ref", body.getString("run_ref"),
            "extraction_traces", traces == null ? List.of() : traces.stream().map(JSONObject::from).map(trace -> trace.getString("id")).toList());
    }

    private JSONObject validatePredicate(String domain, String type, String predicate) {
        var classes = (List<?>) ontology.getJSONRule(domain).get("classDef");
        var definition = classes.stream().map(JSONObject::from).filter(row -> type.equals(row.getString("className"))).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("Extraction target type does not exist"));
        if (predicate == null || predicate.isBlank()) return definition;
        return definition.getJSONArray("attrs").stream().map(JSONObject::from).filter(attr -> predicate.equals(attr.getString("name"))).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("Extraction predicate does not exist"));
    }

    private Object review(String domain, JSONObject body, User user) {
        String kind = required(body, "kind"); if (!Set.of("mention", "assertion").contains(kind)) throw new IllegalArgumentException("Invalid review kind");
        String state = required(body, "state"); if (!Set.of("confirmed", "rejected").contains(state)) throw new IllegalArgumentException("Invalid review state");
        var row = one(domain, kind, required(body, "id"));
        if (!required(body, "document_id").equals(row.get("document_id"))) throw new IllegalArgumentException("Review belongs to another document");
        if ("applied".equals(row.get("state"))) throw new IllegalArgumentException("Adopted facts require their business Action for changes");
        if ("mention".equals(kind) && body.containsKey("target_id")) {
            String type = required(body, "target_class"), id = required(body, "target_id");
            validatePredicate(domain, type, body.getString("property_name")); authority.require(user, type, id);
            authority.requireProperty(user, type, body.getString("property_name"));
            jdbc.update("UPDATE " + table(domain, kind) + " SET target_class=?,target_id=?,property_name=? WHERE id=?", type, id, body.getString("property_name"), row.get("id"));
            var passage = one(domain, "passage", (String) row.get("passage_id"));
            String text = (String) passage.get("text");
            String alias = text.substring(((Number) row.get("start_offset")).intValue(), ((Number) row.get("end_offset")).intValue());
            String termId = digest(passage.get("space_id") + ":" + alias + ":" + type + ":" + id);
            var space = one(domain, "space", (String) passage.get("space_id"));
            var sourceLabels = JSON.parseArray((String) passage.get("labels"), String.class);
            var spaceLabels = JSON.parseArray((String) space.get("labels"), String.class);
            if ("confirmed".equals(state) && spaceLabels.containsAll(sourceLabels)
                && jdbc.queryForObject("SELECT COUNT(*) FROM " + table(domain, "term") + " WHERE id=?", Integer.class, termId) == 0)
                insert(domain, "term", JSONObject.of("id", termId, "space_id", passage.get("space_id"), "text", alias, "language", "und", "target_kind", "object", "target_class", type, "target_id", id, "source", "review"));
        }
        jdbc.update("UPDATE " + table(domain, kind) + " SET state=?,confirmed_by=? WHERE id=?", state, user.getId(), row.get("id"));
        if ("mention".equals(kind)) updateBusinessReference(domain, String.valueOf(row.get("id")));
        return JSONObject.of("id", row.get("id"), "state", state);
    }

    private void updateBusinessReference(String domain, String mentionId) {
        var classes = (List<?>) ontology.getJSONRule(domain).get("classDef");
        for (var value : classes) {
            var definition = JSONObject.from(value);
            String type = definition.getString("className");
            if (type.startsWith("episteme_") || type.startsWith("platform:")) continue;
            String field = EpistemeSchema.referenceField(type);
            var mentionDefinition = classes.stream().map(JSONObject::from).filter(row -> "episteme_mention".equals(row.getString("className"))).findFirst().orElse(null);
            if (mentionDefinition == null || mentionDefinition.getJSONArray("attrs").stream().map(JSONObject::from).noneMatch(attr -> field.equals(attr.getString("name")))) continue;
            jdbc.update("UPDATE " + table(domain, "mention") + " SET \"" + field + "\"=CASE WHEN target_class=? AND target_domain=? AND state='confirmed' THEN target_id ELSE NULL END WHERE id=?", type, domain, mentionId);
        }
    }

    private Object lifecycle(String domain, JSONObject body, String operation, boolean workflow, User user, String lang) {
        String document = required(body, "document_id");
        var original = jdbc.queryForMap("SELECT * FROM " + table(domain, "document") + " WHERE id=? FOR UPDATE", document);
        var previousRefs = evolution == null ? List.<Map<String, Object>>of() : evolution.objectRefs(domain, document);
        int revision = body.getIntValue("revision");
        String version = "publish".equals(operation) ? body.getString("version_id") : null;
        Integer parseRevision = null;
        if ("publish".equals(operation)) {
            var candidate = one(domain, "version", required(body, "version_id"));
            if (!document.equals(candidate.get("document_id"))) throw new IllegalArgumentException("Version is not ready to publish");
            if ("failed".equals(candidate.get("processing_state"))) throw refusal(lang, "EPISTEME_VERSION_FAILED");
            if (!"indexed".equals(candidate.get("processing_state"))) throw refusal(lang, "EPISTEME_VERSION_NOT_READY");
            parseRevision = ((Number) candidate.get("parse_revision")).intValue();
            if (Boolean.FALSE.equals(body.getBoolean("activate"))) return JSONObject.of("document_id", document, "state", "draft", "revision", original.get("revision"));
            if (workflow && "active".equals(original.get("state")) && version.equals(original.get("current_version_id"))
                && parseRevision.equals(original.get("current_parse_revision")))
                return JSONObject.of("document_id", document, "revision", original.get("revision"));
        }
        String now = Instant.now().toString();
        int changed = jdbc.update("UPDATE " + table(domain, "document") + " SET state=?,current_version_id=COALESCE(?,current_version_id),current_parse_revision=COALESCE(?,current_parse_revision),\"updated_at\"=?,revision=revision+1 WHERE id=? AND revision=?",
            "publish".equals(operation) ? "active" : "offline", version, parseRevision, now, document, revision);
        if (changed != 1) throw refusal(lang, "EPISTEME_DOCUMENT_REVISION_CHANGED");
        if ("publish".equals(operation)) {
            if (original.get("current_version_id") != null && !version.equals(original.get("current_version_id")))
                continueEvidence(domain, original, version, parseRevision);
            jdbc.update("UPDATE " + table(domain, "version") + " SET state='superseded' WHERE document_id=? AND id<>? AND state='active'", document, version);
            jdbc.update("UPDATE " + table(domain, "version") + " SET state='active' WHERE id=?", version);
        } else if (original.get("current_version_id") != null) {
            jdbc.update("UPDATE " + table(domain, "assertion") + " SET evidence_state='lost',state=CASE WHEN state='applied' THEN state ELSE 'evidence_lost' END WHERE document_id=? AND state NOT IN ('rejected','evidence_lost')", document);
            jdbc.update("UPDATE " + table(domain, "version") + " SET state='offline' WHERE id=?", original.get("current_version_id"));
        }
        if ("offline".equals(operation) || original.get("current_version_id") != null && (!java.util.Objects.equals(version, original.get("current_version_id"))
            || !java.util.Objects.equals(parseRevision, original.get("current_parse_revision")))) {
            for (String kind : List.of("article", "qa", "proposal"))
                jdbc.update("UPDATE " + table(domain, kind) + " SET state='stale' WHERE EXISTS (SELECT 1 FROM jsonb_array_elements(COALESCE(sources_json,'[]')::jsonb) source WHERE source->>'document_id'=?) AND state NOT IN ('rejected','unanswered','applied')", document);
        }
        if (evolution != null) evolution.recordChange(user, document, operation, previousRefs);
        return JSONObject.of("document_id", document, "revision", revision + 1);
    }

    private List<JSONObject> passageRows(String domain, String version, int revision) {
        return jdbc.queryForList("SELECT * FROM " + table(domain, "passage") + " WHERE version_id=? AND parse_revision=? ORDER BY ordinal", version, revision)
            .stream().map(JSONObject::new).toList();
    }

    /** Publication moves supporting evidence only when its exact content survives; business facts are never changed. */
    private void continueEvidence(String domain, Map<String, Object> previous, String version, int revision) {
        String oldVersion = String.valueOf(previous.get("current_version_id"));
        var before = passageRows(domain, oldVersion, ((Number) previous.get("current_parse_revision")).intValue());
        var after = passageRows(domain, version, revision);
        var matches = EpistemeLineage.match(before, after);
        for (var old : before) {
            var match = matches.stream().filter(item -> item.before().get("id").equals(old.get("id"))).findFirst();
            boolean unchanged = match.isPresent() && match.get().unchanged();
            String evidence = unchanged ? "current" : match.isPresent() ? "changed" : "lost";
            var records = jdbc.queryForList("SELECT * FROM " + table(domain, "assertion") + " WHERE passage_id=? AND state<>'rejected'", old.get("id"));
            for (var record : records) {
                if (unchanged) {
                    var copy = new JSONObject(record);
                    copy.put("id", digest(record.get("id") + ":" + match.get().after().get("id")));
                    copy.put("origin_assertion_id", record.get("origin_assertion_id") == null ? record.get("id") : record.get("origin_assertion_id"));
                    copy.put("passage_id", match.get().after().get("id")); copy.put("evidence_state", "current");
                    if (jdbc.queryForObject("SELECT COUNT(*) FROM " + table(domain, "assertion") + " WHERE id=?", Integer.class, copy.get("id")) == 0) insert(domain, "assertion", copy);
                } else {
                    jdbc.update("UPDATE " + table(domain, "assertion") + " SET evidence_state=?,state=CASE WHEN state='applied' THEN state ELSE ? END WHERE id=?",
                        evidence, match.isPresent() ? "needs_recheck" : "evidence_lost", record.get("id"));
                }
            }
            if (unchanged) {
                for (var record : jdbc.queryForList("SELECT * FROM " + table(domain, "mention") + " WHERE passage_id=? AND state='confirmed'", old.get("id"))) {
                    var copy = new JSONObject();
                    for (String field : EpistemeSchema.TABLES.get("episteme_mention").keySet()) copy.put(field, record.get(field));
                    copy.put("id", digest(record.get("id") + ":" + match.get().after().get("id")));
                    copy.put("passage_id", match.get().after().get("id"));
                    if (jdbc.queryForObject("SELECT COUNT(*) FROM " + table(domain, "mention") + " WHERE id=?", Integer.class, copy.get("id")) == 0) {
                        insert(domain, "mention", copy); updateBusinessReference(domain, copy.getString("id"));
                    }
                }
            }
        }
    }

    private Object index(String domain, JSONObject body, User user) {
        String version = required(body, "version_id");
        String document = required(body, "document_id");
        var current = lockVersion(domain, document, version);
        if ("indexed".equals(current.get("processing_state"))) return JSONObject.of("version_id", version, "duplicate", true);
        Object result = reads.indexVersion(authority.access(user), document, version);
        jdbc.update("UPDATE " + table(domain, "version") + " SET processing_state='indexed',processing_error_code=NULL WHERE id=?", version);
        return result;
    }

    private Object saveTerm(String domain, JSONObject body, User user) {
        one(domain, "space", required(body, "space_id"));
        required(body, "text"); String kind = required(body, "target_kind");
        if (!Set.of("object", "type", "property", "definition").contains(kind)) throw new IllegalArgumentException("Unsupported term target");
        if (!"definition".equals(kind)) validatePredicate(domain, required(body, "target_class"), "property".equals(kind) ? required(body, "target_id") : null);
        if ("object".equals(kind)) authority.require(user, required(body, "target_class"), required(body, "target_id"));
        body.putIfAbsent("language", "und");
        if (!body.containsKey("id")) body.put("id", digest(body.getString("space_id") + ":" + body.getString("language") + ":" + body.getString("text").trim().toLowerCase(java.util.Locale.ROOT)
            + ":" + kind + ":" + body.getString("target_class") + ":" + body.getString("target_id")));
        var previous = jdbc.queryForList("SELECT id,space_id FROM " + table(domain, "term") + " WHERE id=?", body.getString("id"));
        if (!previous.isEmpty()) authority.require(user, "episteme_term", body.getString("id"));
        if (!previous.isEmpty() && !body.getString("space_id").equals(previous.getFirst().get("space_id"))) throw new IllegalArgumentException("Term belongs to another space");
        if (!previous.isEmpty()) jdbc.update("DELETE FROM " + table(domain, "term") + " WHERE id=?", body.getString("id"));
        insert(domain, "term", body); return body;
    }

    private Object feedback(String domain, JSONObject body, User user) {
        one(domain, "space", required(body, "space_id"));
        if (body.getString("qa_id") != null) {
            String id = required(body, "qa_id");
            authority.require(user, "episteme_qa", id);
            var qa = one(domain, "qa", id);
            if (!required(body, "space_id").equals(qa.get("space_id")))
                throw new IllegalArgumentException("Feedback answer belongs to another space");
            for (var source : JSON.parseArray((String) qa.get("sources_json"), JSONObject.class)) {
                authority.require(user, "episteme_passage", source.getString("passage_id"));
                authority.require(user, "episteme_document", source.getString("document_id"));
            }
            body.remove("passage_id"); body.remove("document_id");
            body.put("query", qa.get("question")); body.put("labels", qa.get("labels"));
        } else {
            String passageId = required(body, "passage_id");
            authority.require(user, "episteme_passage", passageId);
            var passage = one(domain, "passage", passageId);
            if (!required(body, "space_id").equals(passage.get("space_id")))
                throw new IllegalArgumentException("Feedback passage belongs to another space");
            body.put("document_id", passage.get("document_id")); body.put("labels", passage.get("labels"));
        }
        body.put("state", "proposed"); body.put("id", UUID.randomUUID().toString()); body.put("created_by", user.getId()); body.put("created_at", Instant.now().toString());
        insert(domain, "feedback", body); return JSONObject.of("id", body.get("id"));
    }

    private void insert(String domain, String kind, JSONObject row) {
        var fields = EpistemeSchema.TABLES.get("episteme_" + kind);
        if (fields == null || !fields.keySet().containsAll(row.keySet())) throw new IllegalArgumentException("Unknown knowledge fields");
        required(row, "id");
        var columns = new ArrayList<>(row.keySet());
        jdbc.update("INSERT INTO " + table(domain, kind) + " (" + String.join(",", columns.stream().map(name -> '"' + name + '"').toList())
            + ") VALUES (" + String.join(",", columns.stream().map(name -> "?").toList()) + ")", columns.stream().map(row::get).toArray());
    }

    private Map<String, Object> one(String domain, String kind, String id) {
        var rows = jdbc.queryForList("SELECT * FROM " + table(domain, kind) + " WHERE id=?", id);
        if (rows.size() != 1) throw new IllegalArgumentException("Knowledge object is unavailable");
        return rows.getFirst();
    }

    private static String table(String domain, String kind) { return EpistemeSchema.table(domain, "episteme_" + kind); }
    private void validateDates(JSONObject body, String lang) {
        String from = body.getString("effective_from"), to = body.getString("effective_to");
        if (from != null && !from.isBlank() && to != null && !to.isBlank() && !Instant.parse(from).isBefore(Instant.parse(to)))
            throw refusal(lang, "EPISTEME_INVALID_DATE_RANGE");
    }
    private static String required(JSONObject value, String key) {
        Object item = value.get(key);
        if (!(item instanceof String text) || text.isBlank()) throw new IllegalArgumentException(key + " must be a nonempty string");
        return text;
    }
    static String digest(String value) { return digest(value.getBytes(StandardCharsets.UTF_8)); }
    private static String digest(byte[] value) {
        try { return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(value)); }
        catch (Exception error) { throw new IllegalStateException(error); }
    }
}
