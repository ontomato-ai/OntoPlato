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
    public static final List<String> OPERATIONS = List.of("save-space", "delete-space", "delete-document", "restore-document", "move-document", "save-document-relation", "register", "update-document", "submit-parsed", "submit-extracted", "index", "review", "publish", "offline", "save-term", "feedback", "save-qa", "review-qa", "save-article", "save-evaluation", "save-evaluation-run", "review-feedback", "save-proposal", "review-proposal", "apply-schema-proposal", "adopt-proposal", "adopt-claim", "save-source", "save-source-item", "save-subscription", "ack-change");
    private static final List<FunctionFile> FILES = List.of(new FunctionFile("main.py", "# ontomato-python:2\nraise RuntimeError('This system Action requires the Episteme native executor')\n"));
    @org.springframework.beans.factory.annotation.Autowired private EpistemeDocumentLifecycle documentLifecycle;
    private final JdbcTemplate jdbc;
    private final TransactionTemplate transaction;
    private final TransactionTemplate failureTransaction;
    private final ActionDao actions;
    private final FunctionDao functions;
    private final AdminService ontology;
    private final EpistemeAuthority authority;
    private final EpistemeReadService reads;
    private final EpistemeExtraction extraction;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeSpaceAccess spaceAccess;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeEvolution evolution;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeParser parser;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeVision vision;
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

    void setKnowledgeOperations(EpistemeKnowledgeOperations knowledgeOperations) {
        this.knowledgeOperations = knowledgeOperations;
    }

    /** Returns the enabled Episteme native operations in canonical order (single source of truth). */
    public List<String> enabledOperations() {
        if (knowledgeOperations == null) return OPERATIONS;
        return OPERATIONS.stream().filter(knowledgeOperations::available).toList();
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
        for (String operation : enabledOperations()) {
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
            if (Set.of("move-document", "save-document-relation", "update-document", "submit-parsed", "submit-extracted", "index", "review", "publish", "offline").contains(operation))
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
                || !EpistemeWorkflow.id(user.getDomainId()).equals(step.workflowId()) || step.stepNo() != 4)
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
        boolean optionalEnhancement = "submit-extracted".equals(operation) && workflowRunId != null
            && body.getBooleanValue("extract") && body.getBooleanValue("optional_enhancement") && !body.getBooleanValue("reextract");
        boolean[] stepEntered = { false };
        try {
            if ("submit-parsed".equals(operation) && body.getBooleanValue("parse_source") && !body.getBooleanValue("queue_only")) {
                if (spaceAccess != null) spaceAccess.requireDocumentWrite(user, required(body, "document_id"));
                var sourceVersion = reads.one(authority.access(user), "version", required(body, "version_id"));
                if (sourceVersion.getIntValue("parse_revision") == 0) {
                    stepEntered[0] = true;
                    // Source conversion is expensive; the short commit below rechecks the version and permissions.
                    parser.populate(user, body, lang);
                }
            }
            if ("submit-extracted".equals(operation) && body.getBooleanValue("extract") && vision != null) {
                stepEntered[0] = true;
                vision.enrich(user, body);
            }
            return transaction.execute(status -> {
                jdbc.queryForObject("SELECT pg_advisory_xact_lock(hashtext(?))", Object.class, domain + receipt);
                if (spaceAccess != null && "save-space".equals(operation) && body.getString("id") != null
                        && jdbc.queryForObject("SELECT count(*) FROM " + table(domain, "space") + " WHERE id=?", Integer.class, body.getString("id")) > 0)
                    spaceAccess.require(user, body.getString("id"), 3);
                if (!Set.of("delete-document", "restore-document").contains(operation) && body.getString("document_id") != null) {
                    var locked = jdbc.queryForList("SELECT state FROM " + table(domain, "document") + " WHERE id=? FOR UPDATE", body.getString("document_id"));
                    if (!locked.isEmpty() && "deleted".equals(locked.getFirst().get("state")))
                        throw refusal(lang, "EPISTEME_DOCUMENT_DELETED");
                }
                if (spaceAccess != null && !Set.of("save-space", "delete-document", "restore-document").contains(operation)) {
                    if (body.getString("document_id") != null && !"feedback".equals(operation))
                        spaceAccess.requireDocumentWrite(user, body.getString("document_id"));
                    else if (body.getString("space_id") != null)
                        spaceAccess.require(user, body.getString("space_id"), Set.of("feedback", "save-qa", "save-evaluation-run").contains(operation) ? 1 : 2);
                }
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
                    case "delete-space" -> deleteSpace(domain, body, user, lang);
                    case "delete-document", "restore-document" -> documentLifecycle.execute(operation, body, user, lang);
                    case "move-document" -> moveDocument(domain, body, user);
                    case "save-document-relation" -> saveDocumentRelation(domain, body, user);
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
            if (optionalEnhancement && stepEntered[0]) {
                String state = error instanceof org.springframework.web.server.ResponseStatusException denied
                    && denied.getStatusCode().value() == 403 ? "restricted" : "failed";
                int updated = failureTransaction.execute(status -> jdbc.update("UPDATE " + table(domain, "version")
                    + " SET enhancement_state=? WHERE id=? AND document_id=? AND processing_state='indexed' AND run_ref=?",
                    state, body.getString("version_id"), body.getString("document_id"), workflowRunId));
                if (updated > 0) return JSONObject.of("enhancement_state", state);
            }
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
        String title = required(body, "title").strip();
        if (title.isEmpty() || title.length() > 200) throw new IllegalArgumentException("Invalid knowledge space title");
        String id = body.getString("id");
        if (body.getBooleanValue("ensure_personal")) id = EpistemeSpaceAccess.personalSpaceId(domain, user.getId());
        if (id == null) id = UUID.randomUUID().toString();
        jdbc.queryForObject("SELECT pg_advisory_xact_lock(hashtext(?))", Object.class, domain + ":space:" + id);
        var rows = jdbc.queryForList("SELECT * FROM " + table(domain, "space") + " WHERE id=? FOR UPDATE", id);
        if (!rows.isEmpty() && body.getBooleanValue("ensure_personal")) return JSONObject.from(rows.getFirst());
        JSONObject previous = rows.isEmpty() ? null : JSONObject.from(rows.getFirst());
        if (previous != null) {
            if (spaceAccess != null) spaceAccess.require(user, id, 3);
            else if (!user.getId().equals(previous.getString("owner_id"))) throw new IllegalArgumentException("Only the space owner may update its metadata");
            if (!body.containsKey("revision") || body.getIntValue("revision") != previous.getIntValue("revision"))
                throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.CONFLICT, "Knowledge space changed; reload before saving");
        }
        String type = body.getString("scope_type");
        if (type == null) type = previous == null ? "personal" : previous.getString("scope_type");
        if (type != null && !EpistemeSpaceAccess.TYPES.contains(type)) throw new IllegalArgumentException("Invalid knowledge space type");
        if (previous != null && !Objects.equals(type, previous.getString("scope_type"))
                && ("scenario".equals(type) || "scenario".equals(previous.getString("scope_type"))))
            throw new IllegalArgumentException("A virtual scope cannot be converted into a physical knowledge base");
        String org = body.getString("organization_id");
        if ("department".equals(type)) {
            if (org == null || jdbc.queryForObject("SELECT count(*) FROM sys_org_unit WHERE domain_id=? AND id=?", Integer.class, domain, org) != 1)
                throw new IllegalArgumentException("Organization is unavailable in this domain");
        } else org = null;
        var grants = body.getJSONArray("access_json");
        if (grants == null) grants = new JSONArray();
        if (grants.size() > 200) throw new IllegalArgumentException("Too many access grants");
        for (Object value : grants) {
            var grant = JSONObject.from(value);
            if (EpistemeSpaceAccess.rank(grant.getString("role")) == 0) throw new IllegalArgumentException("Invalid access role");
            if ("user".equals(grant.getString("kind"))) authority.requireMember(user, required(grant, "id"));
            else if (!"organization".equals(grant.getString("kind")) || jdbc.queryForObject("SELECT count(*) FROM sys_org_unit WHERE domain_id=? AND id=?", Integer.class, domain, required(grant, "id")) != 1)
                throw new IllegalArgumentException("Invalid access recipient");
        }
        var documentIds = body.getList("document_ids", String.class);
        if (documentIds == null) documentIds = List.of();
        if (!"scenario".equals(type) && !documentIds.isEmpty() || documentIds.size() > 1000)
            throw new IllegalArgumentException("Document selection is only available for virtual scopes (at most 1000 documents)");
        for (String documentId : documentIds) authority.require(user, "episteme_document", documentId);
        var row = JSONObject.of("id", id, "title", title, "owner_id", previous == null ? user.getId() : previous.getString("owner_id"),
            "labels", JSON.toJSONString(body.getOrDefault("labels", List.of())), "state", "active", "scope_type", type,
            "organization_id", org, "include_descendants", String.valueOf(body.getBooleanValue("include_descendants")),
            "access_json", grants.toJSONString(), "document_ids", JSON.toJSONString(new LinkedHashSet<>(documentIds)),
            "revision", previous == null ? 1 : previous.getIntValue("revision") + 1);
        if (rows.isEmpty()) insert(domain, "space", row);
        else {
            jdbc.update("UPDATE " + table(domain, "space") + " SET title=?,labels=?,scope_type=?,organization_id=?,include_descendants=?,access_json=?,document_ids=?,revision=? WHERE id=?", title, row.get("labels"), type, org, row.get("include_descendants"), row.get("access_json"), row.get("document_ids"), row.get("revision"), id);
            for (var document : jdbc.queryForList("SELECT id,labels FROM " + table(domain, "document") + " WHERE space_id=? FOR UPDATE", id)) {
                var labels = new java.util.LinkedHashSet<>(JSON.parseArray((String) document.get("labels"), String.class));
                labels.addAll(JSON.parseArray(row.getString("labels"), String.class));
                String inherited = JSON.toJSONString(labels);
                jdbc.update("UPDATE " + table(domain, "document") + " SET labels=?,revision=revision+1 WHERE id=?", inherited, document.get("id"));
                for (String kind : List.of("passage", "mention", "assertion", "extraction", "feedback"))
                    jdbc.update("UPDATE " + table(domain, kind) + " SET labels=? WHERE document_id=?", inherited, document.get("id"));
            }
        }
        io.ontomato.dataengine.util.SaTokenSession.invalidateAuthorizationCache();
        return row;
    }

    /** Retain evidence for audit while the space boundary excludes it from every read and future write. */
    private Object deleteSpace(String domain, JSONObject body, User user, String lang) {
        String id = required(body, "id");
        authority.require(user, "episteme_space", id);
        var rows = jdbc.queryForList("SELECT * FROM " + table(domain, "space") + " WHERE id=? FOR UPDATE", id);
        if (rows.size() != 1)
            throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.NOT_FOUND, "Knowledge space unavailable");
        var previous = JSONObject.from(rows.getFirst());
        boolean manager = spaceAccess != null ? spaceAccess.role(user, previous) == 3
            : "active".equals(previous.getString("state")) && user.getId().equals(previous.getString("owner_id"));
        if (!manager)
            throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.FORBIDDEN, "Knowledge space permission denied");
        if (EpistemeSpaceAccess.isDefaultPersonalSpace(domain, previous))
            throw refusal(lang, "EPISTEME_DEFAULT_SPACE_PROTECTED");
        if (!body.containsKey("revision") || body.getIntValue("revision") != previous.getIntValue("revision"))
            throw refusal(lang, "EPISTEME_SPACE_REVISION_CHANGED");
        int revision = previous.getIntValue("revision") + 1;
        jdbc.update("UPDATE " + table(domain, "space") + " SET state='deleted',revision=? WHERE id=?", revision, id);
        io.ontomato.dataengine.util.SaTokenSession.invalidateAuthorizationCache();
        return JSONObject.of("id", id, "state", "deleted", "revision", revision);
    }

    private Object moveDocument(String domain, JSONObject body, User user) {
        String document = required(body, "document_id"), destination = required(body, "space_id");
        authority.require(user, "episteme_document", document);
        authority.require(user, "episteme_space", destination);
        var target = spaceAccess.require(user, destination, 2);
        if ("scenario".equals(target.getString("scope_type"))) throw new IllegalArgumentException("Add references to a virtual scope instead of moving documents into it");
        var source = one(domain, "document", document);
        if (!user.getId().equals(source.get("owner_id"))) spaceAccess.require(user, String.valueOf(source.get("space_id")), 3);
        var labels = new LinkedHashSet<>(JSON.parseArray(Objects.toString(source.get("labels"), "[]"), String.class));
        labels.addAll(EpistemeSpaceAccess.array(target, "labels").toJavaList(String.class));
        int changed = jdbc.update("UPDATE " + table(domain, "document") + " SET space_id=?,labels=?,revision=revision+1,updated_at=? WHERE id=? AND revision=?",
            destination, JSON.toJSONString(labels), Instant.now().toString(), document, body.getIntValue("revision"));
        if (changed != 1) throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.CONFLICT, "Document changed; reload before moving");
        for (String kind : List.of("passage", "feedback", "change", "source_item"))
            jdbc.update("UPDATE " + table(domain, kind) + " SET space_id=? WHERE document_id=?", destination, document);
        for (String kind : List.of("passage", "mention", "assertion", "extraction", "feedback"))
            jdbc.update("UPDATE " + table(domain, kind) + " SET labels=? WHERE document_id=?", JSON.toJSONString(labels), document);
        jdbc.update("UPDATE " + table(domain, "document_relation") + " SET state='removed' WHERE document_id=? OR target_document_id=?", document, document);
        if (Boolean.TRUE.equals(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, EpistemeSchema.table(domain, "episteme_index"))))
            jdbc.update("UPDATE " + EpistemeSchema.table(domain, "episteme_index") + " SET space_id=? WHERE id IN (SELECT id FROM " + table(domain, "passage") + " WHERE document_id=?)", destination, document);
        io.ontomato.dataengine.util.SaTokenSession.invalidateAuthorizationCache();
        return JSONObject.of("document_id", document, "space_id", destination);
    }

    static JSONObject chunkingOptions(JSONObject supplied) {
        var value = supplied == null ? new JSONObject() : supplied;
        if (!Set.of("maxLength", "overlap", "strategy", "cleanWhitespace", "removeRepeatedHeaders", "corrections").containsAll(value.keySet())) throw new IllegalArgumentException("Unknown chunking option");
        int length = value.containsKey("maxLength") ? value.getIntValue("maxLength") : 1600;
        int overlap = value.containsKey("overlap") ? value.getIntValue("overlap") : 0;
        if (length < 200 || length > 16000 || overlap < 0 || overlap > 2000 || overlap >= length
            || value.containsKey("maxLength") && (!(value.get("maxLength") instanceof Number number) || number.doubleValue() != length)
            || value.containsKey("overlap") && (!(value.get("overlap") instanceof Number number) || number.doubleValue() != overlap))
            throw new IllegalArgumentException("Invalid document chunking options");
        var normalized = JSONObject.of("maxLength", length, "overlap", overlap);
        String strategy = value.getString("strategy");
        if (strategy != null && !Set.of("paragraph", "parent-child").contains(strategy))
            throw new IllegalArgumentException("Unknown knowledge chunking strategy");
        if ("parent-child".equals(strategy)) normalized.put("strategy", strategy);
        for (String key : List.of("cleanWhitespace", "removeRepeatedHeaders")) {
            if (value.containsKey(key) && !(value.get(key) instanceof Boolean)) throw new IllegalArgumentException("Invalid chunking flag");
            if (value.getBooleanValue(key)) normalized.put(key, true);
        }
        var corrections = value.getJSONArray("corrections");
        if (corrections != null && !corrections.isEmpty()) {
            if (corrections.size() > 1000) throw new IllegalArgumentException("Too many passage corrections");
            var entries = new java.util.TreeMap<Integer, JSONObject>();
            for (Object raw : corrections) {
                var item = JSONObject.from(raw);
                Integer ordinal = item.getInteger("ordinal");
                String text = item.getString("text");
                if (ordinal == null || ordinal < 0 || text != null && text.length() > 16000 || entries.containsKey(ordinal))
                    throw new IllegalArgumentException("Invalid passage correction");
                var correction = JSONObject.of("ordinal", ordinal, "exclude", item.getBooleanValue("exclude"));
                if (text != null) correction.put("text", text);
                entries.put(ordinal, correction);
            }
            normalized.put("corrections", entries.values());
        }
        return normalized;
    }

    private Object saveDocumentRelation(String domain, JSONObject body, User user) {
        String sourceId = required(body, "document_id"), targetId = required(body, "target_document_id");
        if (sourceId.equals(targetId)) throw new IllegalArgumentException("A document cannot link to itself");
        authority.require(user, "episteme_document", sourceId);
        authority.require(user, "episteme_document", targetId);
        var source = one(domain, "document", sourceId);
        var target = one(domain, "document", targetId);
        if (!source.get("space_id").equals(target.get("space_id"))) throw new IllegalArgumentException("Documents must belong to the same knowledge space");
        authority.require(user, "episteme_space", String.valueOf(source.get("space_id")));
        String kind = required(body, "kind");
        if (!Set.of("related", "references", "supplements", "supersedes").contains(kind)) throw new IllegalArgumentException("Unsupported document relationship");
        String note = body.getString("note");
        if (note != null && note.length() > 1000) throw new IllegalArgumentException("Relationship note is too long");
        String state = body.getString("state");
        if (state == null) state = "active";
        if (!Set.of("active", "archived").contains(state)) throw new IllegalArgumentException("Invalid relationship state");
        String id = digest(sourceId + ":" + targetId + ":" + kind);
        var labels = new java.util.LinkedHashSet<String>();
        for (var document : List.of(source, target)) {
            if (document.get("labels") instanceof String value) labels.addAll(JSON.parseArray(value, String.class));
        }
        jdbc.update("INSERT INTO " + table(domain, "document_relation")
            + " (id,space_id,document_id,target_document_id,kind,note,labels,state,created_by,created_at) VALUES (?,?,?,?,?,?,?,?,?,?)"
            + " ON CONFLICT (id) DO UPDATE SET note=EXCLUDED.note,labels=EXCLUDED.labels,state=EXCLUDED.state",
            id, source.get("space_id"), sourceId, targetId, kind, note == null ? "" : note, JSON.toJSONString(labels), state, user.getId(), Instant.now().toString());
        return JSONObject.of("id", id, "state", state);
    }

    private static final String OPPORTUNITY_CLASS = "opportunity";
    static final List<String> OPPORTUNITY_ARCHIVE_ATTRIBUTES = List.of(
        "summary", "application_scenario", "next_milestone", "risk_summary",
        "additional_investment_request", "budget_source", "budget_summary", "business_background",
        "business_value", "capability_gaps", "commercial_background", "commercial_terms_summary",
        "competition_analysis", "cost_basis", "customer_first_concern", "customer_precommunication_time",
        "decision_criteria", "decision_process", "eb_consensus", "eb_contact_plan", "go_no_go_reason",
        "implementation_constraints", "investment_boundary", "key_person_feedback", "key_stakeholder_summary",
        "pain_points", "paper_process", "procurement_progress", "procurement_schedule", "project_approval_detail",
        "qualification_summary", "resource_strategy", "response_plan", "scope_excluded", "scope_included",
        "signing_remaining_conditions", "solution_direction", "solution_feasibility", "source_activity",
        "success_criteria", "target_users", "validation_summary", "why_do", "why_now", "why_us");

    /** Ensure an opportunity has its own archive and append confirmed field changes idempotently. */
    /** Persists a retryable change intent before the object write, then commits it to the archive. */
    public Object appendAttributeHistory(User user, JSONObject body, String lang) {
        String phase = required(body, "phase");
        if (!Set.of("prepare", "commit").contains(phase)) throw new IllegalArgumentException("Invalid archive history phase");
        String requestId = required(body, "request_id");
        String prepareId = digest(user.getId() + "\nappend-attribute-history-prepare\n" + requestId);
        if ("prepare".equals(phase)) {
            var payload = new JSONObject(body);
            payload.remove("phase");
            payload.put("actor_label", Objects.toString(user.getUserName(), ""));
            String wirePayload = JSON.toJSONString(payload, com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue);
            String payloadHash = digest(wirePayload);
            return transaction.execute(status -> {
                jdbc.queryForObject("SELECT pg_advisory_xact_lock(hashtext(?))", Object.class, user.getDomainId() + prepareId);
                var prior = jdbc.queryForList("SELECT request_hash,result FROM " + table(user.getDomainId(), "receipt") + " WHERE id=?", prepareId);
                validateOpportunityHistoryInput(user, payload, true);
                if (!prior.isEmpty()) {
                    if (!payloadHash.equals(prior.getFirst().get("request_hash"))) {
                        var stored = jdbc.queryForList("SELECT payload FROM " + table(user.getDomainId(), "opportunity_history_outbox") + " WHERE id=?", prepareId);
                        if (stored.isEmpty() || !sameArchivePreparation(payload,
                                JSONObject.parseObject(String.valueOf(stored.getFirst().get("payload")))))
                            throw new IllegalArgumentException("Archive request id was reused for different content");
                    }
                    return JSON.parseObject((String) prior.getFirst().get("result"));
                }
                var changes = payload.getJSONArray("changes");
                if (!changes.isEmpty()) {
                    var values = opportunityValues(user, payload.getString("object_id"));
                    for (Object value : changes) {
                        var change = JSONObject.from(value);
                        if (!sameValue(values.get(change.getString("attribute_name")), change.get("old_value")))
                            throw new IllegalArgumentException("The opportunity has changed; reload before saving");
                    }
                }
                var result = JSONObject.of("status", "pending");
                jdbc.update("INSERT INTO " + table(user.getDomainId(), "receipt") + " (id,request_hash,result) VALUES (?,?,?)", prepareId, payloadHash, result.toJSONString());
                jdbc.update("INSERT INTO " + table(user.getDomainId(), "opportunity_history_outbox") +
                    " (id,request_hash,user_id,object_id,payload,state) VALUES (?,?,?,?,?,'pending') ON CONFLICT (id) DO NOTHING",
                    prepareId, payloadHash, user.getId(), payload.getString("object_id"), wirePayload);
                return result;
            });
        }
        var pending = jdbc.queryForList("SELECT request_hash,result FROM " + table(user.getDomainId(), "receipt") + " WHERE id=?", prepareId);
        if (pending.isEmpty()) throw new IllegalArgumentException("No prepared opportunity archive change exists");
        var outbox = jdbc.queryForList("SELECT state,payload FROM " + table(user.getDomainId(), "opportunity_history_outbox") + " WHERE id=?", prepareId);
        if (outbox.isEmpty()) throw new IllegalStateException("Prepared opportunity history is missing its durable outbox row");
        var receipt = JSON.parseObject((String) pending.getFirst().get("result"));
        var storedPayload = String.valueOf(outbox.getFirst().get("payload"));
        var payload = JSONObject.parseObject(storedPayload);
        if (!Objects.equals(body.getString("object_id"), payload.getString("object_id"))
                || !Objects.equals(body.getString("space_id"), payload.getString("space_id"))
                || !Objects.equals(body.getString("origin_action_id"), payload.getString("origin_action_id")))
            throw new org.springframework.web.server.ResponseStatusException(org.springframework.http.HttpStatus.FORBIDDEN,
                "Prepared history belongs to a different opportunity or space");
        validateOpportunityHistoryInput(user, payload, false);
        if ("completed".equals(receipt.getString("status"))) return receipt.getJSONObject("result");
        if (!"pending".equals(receipt.getString("status"))) throw new IllegalStateException("Invalid archive receipt state");
        if (!digest(storedPayload).equals(String.valueOf(pending.getFirst().get("request_hash"))))
            throw new IllegalStateException("Opportunity archive outbox payload failed its integrity check");
        payload.put("event_id", prepareId);
        try {
            var result = appendOpportunityArchive(user, payload, lang);
            transaction.executeWithoutResult(status -> {
                jdbc.update("UPDATE " + table(user.getDomainId(), "receipt") + " SET result=? WHERE id=? AND request_hash=?",
                    JSONObject.of("status", "completed", "result", result).toJSONString(), prepareId, pending.getFirst().get("request_hash"));
                jdbc.update("UPDATE " + table(user.getDomainId(), "opportunity_history_outbox") +
                    " SET state='completed',attempts=attempts+1,last_error=NULL,updated_at=now(),completed_at=now() WHERE id=?", prepareId);
            });
            return result;
        } catch (RuntimeException error) {
            transaction.executeWithoutResult(status -> jdbc.update("UPDATE " + table(user.getDomainId(), "opportunity_history_outbox") +
                " SET state='pending',attempts=attempts+1,last_error=?,updated_at=now() WHERE id=? AND state='pending'", error.getClass().getSimpleName(), prepareId));
            throw error;
        }
    }

    private void validateOpportunityArchiveSchema(String domain) {
        var definitions = JSONObject.from(ontology.getJSONRule(domain)).getJSONArray("classDef");
        var found = definitions == null ? List.<JSONObject>of() : definitions.stream().map(JSONObject::from)
            .filter(item -> OPPORTUNITY_CLASS.equals(item.getString("className"))).toList();
        if (found.size() != 1) throw new IllegalArgumentException("Opportunity schema is unavailable");
        var attrs = found.getFirst().getJSONArray("attrs");
        if (attrs == null) throw new IllegalArgumentException("Opportunity attributes are unavailable");
        var available = attrs.stream().map(JSONObject::from).filter(item -> !Boolean.FALSE.equals(item.getBoolean("enable")))
            .map(item -> item.getString("name")).collect(java.util.stream.Collectors.toSet());
        if (!available.containsAll(OPPORTUNITY_ARCHIVE_ATTRIBUTES))
            throw new IllegalArgumentException("One or more opportunity archive fields are not enabled");
        String table = EpistemeSchema.table(domain, "episteme_opportunity_archive");
        if (!Boolean.TRUE.equals(jdbc.queryForObject("SELECT to_regclass(?) IS NOT NULL", Boolean.class, table)))
            throw new IllegalStateException("Opportunity archive protection schema is not installed");
    }

    static boolean sameArchivePreparation(JSONObject left, JSONObject right) {
        return normalizedArchivePreparation(left).equals(normalizedArchivePreparation(right));
    }

    private static JSONObject normalizedArchivePreparation(JSONObject body) {
        var normalized = new JSONObject(body);
        normalized.remove("actor_label");
        var changes = new LinkedHashMap<String, JSONObject>();
        for (Object item : body.getJSONArray("changes")) {
            var change = new JSONObject(JSONObject.from(item));
            change.remove("changed_at");
            change.remove("section_title");
            changes.put(change.getString("attribute_name"), change);
        }
        normalized.put("changes", changes);
        return normalized;
    }

    private void validateOpportunityHistoryInput(User user, JSONObject body, boolean preparing) {
        String className = required(body, "class_name");
        String objectId = required(body, "object_id");
        String spaceId = required(body, "space_id");
        String title = required(body, "document_title").strip();
        var attributes = body.getList("attribute_names", String.class);
        if (!OPPORTUNITY_CLASS.equals(className) || title.isEmpty() || title.length() > 200
                || attributes == null || attributes.size() != OPPORTUNITY_ARCHIVE_ATTRIBUTES.size()
                || !new LinkedHashSet<>(attributes).equals(new LinkedHashSet<>(OPPORTUNITY_ARCHIVE_ATTRIBUTES)))
            throw new IllegalArgumentException("Invalid complete 45-field opportunity archive request");
        var changes = body.getJSONArray("changes");
        if (changes == null) throw new IllegalArgumentException("History changes must be an array");
        if (changes.size() > attributes.size()) throw new IllegalArgumentException("Too many opportunity field changes");
        boolean ensureOnly = body.getBooleanValue("ensure_only");
        var fields = new LinkedHashSet<String>();
        if (!ensureOnly && changes.isEmpty()) throw new IllegalArgumentException("At least one field change is required");
        for (Object value : changes) {
            if (!(value instanceof Map<?, ?>)) throw new IllegalArgumentException("Invalid history change");
            var change = JSONObject.from(value);
            String attribute = required(change, "attribute_name");
            if (!fields.add(attribute)) throw new IllegalArgumentException("Duplicate history field");
            if (!OPPORTUNITY_ARCHIVE_ATTRIBUTES.contains(attribute)) throw new IllegalArgumentException("Field is outside the opportunity archive contract");
            required(change, "section_title"); required(change, "changed_at"); required(change, "source");
            if (!change.containsKey("old_value") || !change.containsKey("new_value")
                    || !archiveTextValue(change.get("old_value")) || !archiveTextValue(change.get("new_value"))
                    || sameValue(change.get("old_value"), change.get("new_value")))
                throw new IllegalArgumentException("A history change requires distinct old and new text values");
        }
        if (ensureOnly != changes.isEmpty()) throw new IllegalArgumentException("Invalid archive initialization or history payload");
        if (!ensureOnly && !required(body, "mutation_marker").matches("【普通信息修改 #[0-9a-f]{32}】"))
            throw new IllegalArgumentException("Invalid business write receipt marker");
        if (ensureOnly && (!required(body, "mutation_marker").startsWith("【商机创建回执】")
                || required(body, "mutation_marker").length() > 150))
            throw new IllegalArgumentException("Invalid opportunity creation receipt marker");
        if (!ensureOnly || !preparing) authority.require(user, className, objectId);
        else validateOpportunityArchiveSchema(user.getDomainId());
        for (String attribute : attributes) authority.requireProperty(user, className, attribute);
        if (spaceAccess != null) {
            var space = spaceAccess.require(user, spaceId, 2);
            if ("scenario".equals(space.getString("scope_type"))) throw new IllegalArgumentException("Opportunity archives require a physical knowledge space");
        } else one(user.getDomainId(), "space", spaceId);
    }

    private record OpportunityArchivePlan(String documentId, String versionId, JSONObject readyResult) {}

    private Object appendOpportunityArchive(User user, JSONObject body, String lang) {
        String requestId = required(body, "request_id");
        String commitReceiptId = digest(user.getId() + "\nappend-attribute-history\n" + requestId);
        String commitHash = digest(body.toJSONString());
        String lockKey = user.getDomainId() + ":opportunity-archive:" + required(body, "object_id");
        java.sql.Connection lockConnection = org.springframework.jdbc.datasource.DataSourceUtils.getConnection(jdbc.getDataSource());
        boolean locked = false;
        try {
            try (var statement = lockConnection.prepareStatement("SELECT pg_try_advisory_lock(hashtext(?))")) {
                statement.setString(1, lockKey);
                try (var result = statement.executeQuery()) {
                    locked = result.next() && result.getBoolean(1);
                }
            }
            if (!locked) throw new org.springframework.web.server.ResponseStatusException(
                org.springframework.http.HttpStatus.CONFLICT, "An archive write is already running for this opportunity");
            var prior = jdbc.queryForList("SELECT request_hash,result FROM " + table(user.getDomainId(), "receipt") + " WHERE id=?", commitReceiptId);
            if (!prior.isEmpty()) {
                if (!commitHash.equals(prior.getFirst().get("request_hash"))) throw new IllegalArgumentException("Archive request id was reused for different content");
                return JSON.parseObject((String) prior.getFirst().get("result"));
            }
            OpportunityArchivePlan plan = transaction.execute(status -> prepareOpportunityArchive(user, body, lang));
            if (plan.readyResult() != null) {
                persistArchiveReceipt(user, commitReceiptId, commitHash, plan.readyResult());
                return plan.readyResult();
            }
            var version = one(user.getDomainId(), "version", plan.versionId());
            var parse = JSONObject.of("document_id", plan.documentId(), "version_id", plan.versionId(),
                "parse_revision", Math.max(1, ((Number) version.get("parse_revision")).intValue()),
                "parse_source", true, "queue_only", false);
            if (((Number) version.get("parse_revision")).intValue() == 0) parser.populate(user, parse, lang);
            transaction.execute(status -> parsed(user.getDomainId(), parse, user, lang, null));
            transaction.execute(status -> index(user.getDomainId(), JSONObject.of("document_id", plan.documentId(), "version_id", plan.versionId()), user));
            JSONObject result = transaction.execute(status -> {
                var document = one(user.getDomainId(), "document", plan.documentId());
                var latest = jdbc.queryForList("SELECT id FROM " + table(user.getDomainId(), "version") + " WHERE document_id=? ORDER BY version_no DESC LIMIT 1", plan.documentId());
                if (latest.isEmpty() || !plan.versionId().equals(String.valueOf(latest.getFirst().get("id"))))
                    throw refusal(lang, "EPISTEME_DOCUMENT_REVISION_CHANGED");
                if (!("active".equals(document.get("state")) && plan.versionId().equals(document.get("current_version_id")))) {
                    lifecycle(user.getDomainId(), JSONObject.of("document_id", plan.documentId(), "version_id", plan.versionId(),
                        "revision", ((Number) document.get("revision")).intValue(), "activate", true), "publish", false, user, lang);
                }
                var verified = one(user.getDomainId(), "document", plan.documentId());
                if (!"active".equals(verified.get("state")) || !plan.versionId().equals(verified.get("current_version_id")))
                    throw new IllegalStateException("Published opportunity archive could not be verified");
                ensureOpportunityMention(user, plan.documentId(), plan.versionId(), required(body, "object_id"));
                var completed = JSONObject.of("status", body.getJSONArray("changes").isEmpty() ? "archive_ready" : "history_appended", "document_id", plan.documentId(),
                    "version_id", plan.versionId(), "revision", verified.get("revision"),
                    "bindings", OPPORTUNITY_ARCHIVE_ATTRIBUTES.size(), "changes", body.getJSONArray("changes").size());
                jdbc.update("INSERT INTO " + table(user.getDomainId(), "receipt") + " (id,request_hash,result) VALUES (?,?,?)",
                    commitReceiptId, commitHash, completed.toJSONString());
                return completed;
            });
            return result;
        } catch (java.sql.SQLException error) {
            throw new IllegalStateException("Opportunity archive lock failed", error);
        } finally {
            if (locked) {
                try (var statement = lockConnection.prepareStatement("SELECT pg_advisory_unlock(hashtext(?))")) {
                    statement.setString(1, lockKey); statement.execute();
                } catch (java.sql.SQLException unlockFailure) {
                    try { lockConnection.abort(Runnable::run); }
                    catch (java.sql.SQLException abortFailure) { unlockFailure.addSuppressed(abortFailure); }
                    throw new IllegalStateException("Could not release the opportunity archive lock", unlockFailure);
                } finally {
                    org.springframework.jdbc.datasource.DataSourceUtils.releaseConnection(lockConnection, jdbc.getDataSource());
                }
            } else {
                org.springframework.jdbc.datasource.DataSourceUtils.releaseConnection(lockConnection, jdbc.getDataSource());
            }
        }
    }

    private OpportunityArchivePlan prepareOpportunityArchive(User user, JSONObject body, String lang) {
        String className = required(body, "class_name"), objectId = required(body, "object_id"), spaceId = required(body, "space_id");
        String title = required(body, "document_title").strip();
        var attributes = body.getList("attribute_names", String.class);
        var changes = body.getJSONArray("changes");
        if (changes == null) changes = new JSONArray();
        authority.require(user, className, objectId);
        for (String attribute : attributes) authority.requireProperty(user, className, attribute);
        if (spaceAccess != null) spaceAccess.require(user, spaceId, 2);
        var currentValues = opportunityValues(user, objectId);
        Object notes = currentValues.get("notes");
        if (changes.isEmpty()) verifyOpportunityCreation(body, currentValues);
        else verifyOpportunityMutation(body, notes);
        Object businessCode = currentValues.get("opportunity_code");
        if (!(businessCode instanceof String value) || value.isBlank())
            throw new IllegalStateException("The saved opportunity business code is required for its archive title");
        String expectedTitle = opportunityArchiveTitle(value, objectId);
        if (!expectedTitle.equals(title)) throw new IllegalArgumentException("Opportunity archive title does not match the naming contract");
        String bindingTable = table(user.getDomainId(), "attribute_document_binding");
        var existingBindings = jdbc.queryForList("SELECT attribute_name,document_id,space_id FROM " + bindingTable + " WHERE class_name=? AND object_id=?", className, objectId);
        var targetDocs = existingBindings.stream().filter(row -> attributes.contains(String.valueOf(row.get("attribute_name"))))
            .map(row -> String.valueOf(row.get("document_id"))).distinct().toList();
        if (targetDocs.size() > 1) throw new IllegalStateException("Opportunity archive fields are bound to multiple documents; reconcile them before writing");
        String documentId = targetDocs.isEmpty() ? resolveExistingOpportunityArchive(user.getDomainId(), className, objectId, spaceId) : targetDocs.getFirst();
        String content;
        Integer docRevision = null;
        String oldVersion = null;
        JSONObject chunking = chunkingOptions(null);
        if (documentId == null) {
            content = initialOpportunityArchive(title, objectId);
        } else {
            authority.require(user, "episteme_document", documentId);
            if (spaceAccess != null) spaceAccess.requireDocumentWrite(user, documentId);
            var document = one(user.getDomainId(), "document", documentId);
            if (!spaceId.equals(document.get("space_id")) || "offline".equals(document.get("state")) || "deleted".equals(document.get("state")))
                throw new IllegalStateException("The bound opportunity archive is unavailable in the configured archive space");
            if (!title.equals(document.get("title"))) {
                docRevision = ((Number) document.get("revision")).intValue();
                updateDocument(user.getDomainId(), JSONObject.of("document_id", documentId, "revision", docRevision, "title", title), user, lang);
                docRevision++;
                document = one(user.getDomainId(), "document", documentId);
            }
            if (!jdbc.queryForList("SELECT 1 FROM " + bindingTable + " WHERE document_id=? AND (class_name<>? OR object_id<>?) LIMIT 1",
                    documentId, className, objectId).isEmpty())
                throw new IllegalStateException("The bound opportunity archive is shared by multiple records");
            docRevision = ((Number) document.get("revision")).intValue();
            if (document.get("current_version_id") != null) oldVersion = String.valueOf(document.get("current_version_id"));
            else {
                var drafts = jdbc.queryForList("SELECT id FROM " + table(user.getDomainId(), "version") + " WHERE document_id=? ORDER BY version_no DESC LIMIT 1", documentId);
                if (!drafts.isEmpty()) oldVersion = String.valueOf(drafts.getFirst().get("id"));
            }
            if (oldVersion == null) content = initialOpportunityArchive(title, objectId);
            else {
                var previous = one(user.getDomainId(), "version", oldVersion);
                if (!(previous.get("filename") instanceof String file) || !file.toLowerCase(java.util.Locale.ROOT).endsWith(".md"))
                    throw new IllegalStateException("The bound opportunity archive must be a Markdown document");
                if (previous.get("chunking_json") instanceof String chunkingJson && !chunkingJson.isBlank()) {
                    chunking = JSON.parseObject(chunkingJson);
                    chunking.remove("corrections");
                }
                byte[] bytes = jdbc.queryForObject("SELECT bytes FROM " + table(user.getDomainId(), "media") + " WHERE id=?", byte[].class, previous.get("media_ref"));
                content = new String(bytes, StandardCharsets.UTF_8);
            }
        }
        content = canonicalizeArchiveHeading(content, title);
        String eventMarker = required(body, "event_id");
        if (!changes.isEmpty() && !content.contains("<!-- archive-event:" + eventMarker + " -->"))
            content = appendOpportunityChanges(content, changes, eventMarker, user.getId(), body.getString("actor_label"));
        String filename = title.replace((char) 92, '_').replaceAll("[/:*?\"<>|\\r\\n]", "_");
        if (!filename.toLowerCase(java.util.Locale.ROOT).endsWith(".md")) filename += ".md";
        var registration = JSONObject.of("space_id", spaceId, "title", title, "document_type", "opportunity",
            "filename", filename, "mime", "text/markdown",
            "bytes", Base64.getEncoder().encodeToString(content.getBytes(StandardCharsets.UTF_8)),
            "chunking", chunking, "independent_document", documentId == null);
        if (documentId != null) {
            registration.put("document_id", documentId);
            if (oldVersion != null) {
                registration.put("edited_from_version_id", oldVersion);
                registration.put("expected_document_revision", docRevision);
                registration.put("expected_current_version_id", one(user.getDomainId(), "document", documentId).get("current_version_id") == null ? "" : String.valueOf(one(user.getDomainId(), "document", documentId).get("current_version_id")));
            }
        }
        var registered = JSONObject.from(register(user.getDomainId(), registration, user, lang));
        documentId = registered.getString("document_id");
        String versionId = registered.getString("version_id");
        bindOpportunityArchive(user, objectId, spaceId, documentId);
        return new OpportunityArchivePlan(documentId, versionId, null);
    }

    private String resolveExistingOpportunityArchive(String domain, String className, String objectId, String spaceId) {
        var candidates = jdbc.queryForList("SELECT DISTINCT d.id FROM " + table(domain, "mention") + " m "
            + "JOIN " + table(domain, "document") + " d ON d.id=m.document_id "
            + "JOIN " + table(domain, "passage") + " p ON p.id=m.passage_id "
            + "JOIN " + table(domain, "version") + " v ON v.id=p.version_id "
            + "WHERE m.target_domain=? AND m.target_class=? AND m.target_id=? AND m.state='confirmed' "
            + "AND d.space_id=? AND d.state='active' AND d.current_version_id=p.version_id "
            + "AND d.current_parse_revision=p.parse_revision AND lower(v.filename) LIKE '%.md'",
            domain, className, objectId, spaceId);
        if (candidates.isEmpty()) return null;
        if (candidates.size() != 1) throw new IllegalStateException("Multiple active Markdown archives are confirmed for this opportunity");
        String document = String.valueOf(candidates.getFirst().get("id"));
        var targets = jdbc.queryForList("SELECT DISTINCT m.target_id FROM " + table(domain, "mention") + " m "
            + "JOIN " + table(domain, "document") + " d ON d.id=m.document_id "
            + "JOIN " + table(domain, "passage") + " p ON p.id=m.passage_id "
            + "WHERE m.document_id=? AND m.target_domain=? AND m.target_class=? AND m.state='confirmed' "
            + "AND d.current_version_id=p.version_id AND d.current_parse_revision=p.parse_revision",
            document, domain, OPPORTUNITY_CLASS);
        if (targets.size() != 1 || !objectId.equals(String.valueOf(targets.getFirst().get("target_id"))))
            throw new IllegalStateException("The existing archive also references another opportunity; reconcile the links before reusing it");
        return document;
    }

    private void bindOpportunityArchive(User user, String objectId, String spaceId, String documentId) {
        String archive = table(user.getDomainId(), "opportunity_archive");
        jdbc.update("INSERT INTO " + archive + " (document_id,object_id) VALUES (?,?) ON CONFLICT DO NOTHING", documentId, objectId);
        var protectedIds = jdbc.queryForList("SELECT document_id FROM " + archive + " WHERE object_id=?", String.class, objectId);
        if (!List.of(documentId).equals(protectedIds)) throw new IllegalStateException("Opportunity archive has a different protected document");
        String bindings = table(user.getDomainId(), "attribute_document_binding");
        for (String attribute : OPPORTUNITY_ARCHIVE_ATTRIBUTES) jdbc.update("INSERT INTO " + bindings +
            " (class_name,object_id,attribute_name,document_id,space_id,created_by) VALUES (?,?,?,?,?,?) " +
            "ON CONFLICT (class_name,object_id,attribute_name) DO NOTHING",
            OPPORTUNITY_CLASS, objectId, attribute, documentId, spaceId, user.getId());
        int count = jdbc.queryForList("SELECT attribute_name FROM " + bindings +
            " WHERE class_name=? AND object_id=? AND document_id=? AND space_id=?", OPPORTUNITY_CLASS, objectId, documentId, spaceId)
            .stream().filter(row -> OPPORTUNITY_ARCHIVE_ATTRIBUTES.contains(String.valueOf(row.get("attribute_name")))).toList().size();
        if (count != OPPORTUNITY_ARCHIVE_ATTRIBUTES.size()) throw new IllegalStateException("Opportunity archive bindings changed during initialization");
    }

    private void ensureOpportunityMention(User user, String document, String version, String objectId) {
        String domain = user.getDomainId();
        var versionRow = one(domain, "version", version);
        var passages = passageRows(domain, version, ((Number) versionRow.get("parse_revision")).intValue());
        var existing = jdbc.queryForList("SELECT 1 FROM " + table(domain, "mention") + " m JOIN " + table(domain, "passage")
            + " p ON p.id=m.passage_id WHERE m.document_id=? AND m.target_domain=? AND m.target_class=? AND m.target_id=?"
            + " AND m.state='confirmed' AND p.version_id=? LIMIT 1", document, domain, OPPORTUNITY_CLASS, objectId, version);
        if (!existing.isEmpty()) return;
        for (var passage : passages) {
            String text = passage.getString("text");
            int begin = text.indexOf(objectId);
            if (begin < 0) continue;
            var mention = JSONObject.of("id", digest(version + ":opportunity:" + objectId),
                "passage_id", passage.getString("id"), "target_domain", domain, "target_class", OPPORTUNITY_CLASS,
                "target_id", objectId, "start_offset", begin, "end_offset", begin + objectId.length(),
                "quote", objectId, "confidence", 1.0);
            extracted(domain, JSONObject.of("document_id", document, "mentions", JSONArray.of(mention)), user);
            return;
        }
        throw new IllegalStateException("The current archive has no opportunity identity anchor");
    }

    private void persistArchiveReceipt(User user, String id, String hash, JSONObject result) {
        transaction.executeWithoutResult(status -> jdbc.update("INSERT INTO " + table(user.getDomainId(), "receipt") +
            " (id,request_hash,result) VALUES (?,?,?) ON CONFLICT (id) DO NOTHING", id, hash, result.toJSONString()));
    }

    private Map<String, Object> opportunityValues(User user, String objectId) {
        var live = reads.liveObject(authority.access(user), OPPORTUNITY_CLASS, objectId);
        var values = new LinkedHashMap<String, Object>();
        for (Object item : live.getJSONArray("properties")) {
            var property = JSONObject.from(item);
            values.put(property.getString("name"), property.get("value"));
        }
        return values;
    }

    private static void verifyOpportunityCreation(JSONObject body, Map<String, Object> values) {
        String marker = required(body, "mutation_marker");
        String notes = values.get("notes") instanceof String text ? text : "";
        String first = notes.lines().findFirst().orElse("");
        if (!marker.equals(first) || values.get("name") == null || values.get("opportunity_code") == null)
            throw new IllegalStateException("A verified opportunity creation receipt is required before creating its archive");
        String prefix = "【商机创建回执】";
        JSONObject receipt;
        try { receipt = JSONObject.parseObject(first.substring(prefix.length())); }
        catch (RuntimeException invalid) { throw new IllegalStateException("Opportunity creation receipt is invalid"); }
        String requestHash = receipt == null ? null : receipt.getString("request_hash");
        if (requestHash == null || !requestHash.matches("[0-9a-f]{64}"))
            throw new IllegalStateException("Opportunity creation receipt is invalid");
    }

    private static void verifyOpportunityMutation(JSONObject body, Object storedNotes) {
        String marker = required(body, "mutation_marker");
        var lines = storedNotes instanceof String text ? text.lines().toList() : List.<String>of();
        int line = lines.indexOf(marker);
        if (line < 0 || line + 1 >= lines.size())
            throw new IllegalStateException("An opportunity write receipt is required before publishing history");
        var business = JSONObject.parseObject(lines.get(line + 1));
        var fields = business == null ? null : business.getList("fields", String.class);
        if (fields == null || !Objects.equals(body.getString("request_id"), business.getString("archive_request_id"))
                || body.getJSONArray("changes").stream().map(JSONObject::from)
                    .anyMatch(change -> !fields.contains(change.getString("attribute_name"))))
            throw new IllegalStateException("The opportunity write receipt does not match the prepared history");
    }

    private static boolean archiveTextValue(Object value) {
        return value == null || (value instanceof String text && text.length() <= 32000);
    }

    private static boolean sameValue(Object left, Object right) {
        if (left == right) return true;
        if (left == null || right == null) return false;
        if (left instanceof Number a && right instanceof Number b)
            return new java.math.BigDecimal(a.toString()).compareTo(new java.math.BigDecimal(b.toString())) == 0;
        return Objects.equals(left, right);
    }

    static String opportunityArchiveTitle(String opportunityCode, String objectId) {
        if (opportunityCode == null || opportunityCode.isBlank() || objectId == null || objectId.isBlank())
            throw new IllegalArgumentException("A saved business code and object identity are required for an archive title");
        if (opportunityCode.length() > 120 || objectId.length() > 200
                || opportunityCode.codePoints().anyMatch(Character::isISOControl)
                || objectId.codePoints().anyMatch(Character::isISOControl)
                || opportunityCode.contains("/") || opportunityCode.contains(String.valueOf((char) 92))
                || objectId.contains("/") || objectId.contains(String.valueOf((char) 92)))
            throw new IllegalArgumentException("Invalid business code or object identity for an archive title");
        return "商机档案 - " + opportunityCode + " - " + objectId + ".md";
    }

    private static String initialOpportunityArchive(String title, String id) {
        return "# " + title + "\n\n## 商机档案\n\n- 商机标识：" + id
            + "\n- 本体保存当前值，本档案保留已确认的字段变更历史。\n\n";
    }

    static String canonicalizeArchiveHeading(String markdown, String title) {
        if (markdown == null || markdown.isBlank()) return "# " + title + "\n";
        var frontMatter = java.util.regex.Pattern.compile("\\A---\\r?\\n.*?^---[ \\t]*(?:\\r?\\n|\\z)",
            java.util.regex.Pattern.DOTALL | java.util.regex.Pattern.MULTILINE).matcher(markdown);
        int start = frontMatter.find() ? frontMatter.end() : 0;
        int heading = start;
        while (heading < markdown.length()) {
            int newline = markdown.indexOf('\n', heading);
            if (newline < 0 || !markdown.substring(heading, newline).isBlank()) break;
            heading = newline + 1;
        }
        int end = markdown.indexOf('\n', heading);
        String first = markdown.substring(heading, end < 0 ? markdown.length() : end);
        if (first.startsWith("# ")) {
            String newline = end >= 0 && first.endsWith("\r") ? "\r" : "";
            return markdown.substring(0, heading) + "# " + title + newline + (end < 0 ? "\n" : markdown.substring(end));
        }
        return markdown.substring(0, start) + "# " + title + "\n\n" + markdown.substring(start);
    }

    static String appendOpportunityChanges(String content, JSONArray changes, String requestId, String actorId, String actorLabel) {
        var output = new StringBuilder(content);
        if (!content.endsWith("\n\n")) output.append(content.endsWith("\n") ? "\n" : "\n\n");
        output.append("<!-- archive-event:").append(requestId).append(" -->\n");
        String actor = actorLabel == null || actorLabel.isBlank() || actorLabel.equals(actorId) ? actorId : actorLabel + "（" + actorId + "）";
        for (Object value : changes) {
            var change = JSONObject.from(value);
            String attribute = change.getString("attribute_name");
            String label = change.getString("attribute_label");
            output.append("## ").append(archiveText(change.getString("section_title"))).append("\n\n")
                .append("- 字段：").append(archiveText(label == null ? attribute : label)).append(" (").append(attribute).append(")\n")
                .append("- 变更时间：").append(archiveText(change.getString("changed_at"))).append("\n")
                .append("- 操作人：").append(archiveText(actor)).append("\n")
                .append("- 来源：").append(archiveText(change.getString("source"))).append("\n")
                .append("- 原值：").append(archiveValue(change.get("old_value"))).append("\n")
                .append("- 新值：").append(archiveValue(change.get("new_value"))).append("\n\n");
        }
        return output.toString();
    }

    private static String archiveText(String text) {
        return text.replaceAll("[\\r\\n]+", " ").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
            .replace("[", "&#91;").replace("]", "&#93;").replace(String.valueOf((char) 0), "");
    }

    private static String archiveValue(Object value) {
        if (value == null) return "（未填写）";
        String text = JSON.toJSONString(value);
        int longest = 0, run = 0;
        for (int i = 0; i < text.length(); i++) {
            run = text.charAt(i) == 96 ? run + 1 : 0;
            longest = Math.max(longest, run);
        }
        String fence = String.valueOf((char) 96).repeat(longest + 1);
        return fence + text + fence;
    }

    private Object register(String domain, JSONObject body, User user, String lang) {
        String chunking = chunkingOptions(body.getJSONObject("chunking")).toJSONString();
        String space = required(body, "space_id"); var spaceRecord = one(domain, "space", space);
        if ("scenario".equals(spaceRecord.get("scope_type"))) throw new IllegalArgumentException("Choose a physical knowledge base for uploads");
        for (String key : List.of("effective_from", "effective_to", "review_at")) {
            String date = body.getString(key); if (date != null && !date.isBlank()) Instant.parse(date);
        }
        validateDates(body, lang);
        byte[] bytes = Base64.getDecoder().decode(required(body, "bytes"));
        if (bytes.length > 256 * 1024 * 1024) throw refusal(lang, "EPISTEME_FILE_TOO_LARGE");
        String hash = digest(bytes);
        String documentId = body.getString("document_id");
        jdbc.queryForObject("SELECT pg_advisory_xact_lock(hashtext(?))", Object.class, domain + space + hash);
        if ((documentId == null || documentId.isBlank()) && !body.getBooleanValue("independent_document")) {
            var duplicates = jdbc.queryForList("SELECT v.id,v.document_id FROM " + table(domain, "version") + " v JOIN " + table(domain, "document")
                + " d ON d.id=v.document_id WHERE d.space_id=? AND v.file_hash=? AND COALESCE(v.chunking_json,?)=?", space, hash, chunkingOptions(null).toJSONString(), chunking);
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
        if (!docs.isEmpty()) {
            if (!space.equals(docs.getFirst().get("space_id"))) throw new IllegalArgumentException("Document belongs to a different space");
            if ("offline".equals(docs.getFirst().get("state"))) throw refusal(lang, "EPISTEME_DOCUMENT_OFFLINE");
            if (spaceAccess != null) spaceAccess.requireDocumentWrite(user, documentId);
        }
        var duplicate = jdbc.queryForList("SELECT * FROM " + table(domain, "version") + " WHERE document_id=? AND file_hash=? AND COALESCE(chunking_json,?)=?",
            documentId, hash, chunkingOptions(null).toJSONString(), chunking);
        if (!duplicate.isEmpty()) return JSONObject.of("document_id", documentId, "version_id", duplicate.getFirst().get("id"), "duplicate", true);
        if (body.containsKey("edited_from_version_id")) {
            var latest = jdbc.queryForList("SELECT id FROM " + table(domain, "version") + " WHERE document_id=? ORDER BY version_no DESC LIMIT 1", documentId);
            if (docs.isEmpty() || latest.isEmpty() || !body.containsKey("expected_document_revision")
                    || docs.getFirst().get("revision") == null
                    || ((Number) docs.getFirst().get("revision")).intValue() != body.getIntValue("expected_document_revision")
                    || !java.util.Objects.toString(docs.getFirst().get("current_version_id"), "").equals(body.getString("expected_current_version_id"))
                    || !latest.getFirst().get("id").equals(body.getString("edited_from_version_id")))
                throw refusal(lang, "EPISTEME_DOCUMENT_REVISION_CHANGED");
        }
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
        } else {
            // Existing-document scope and contribution permission were checked before the idempotent version lookup.
        }
        String version = UUID.randomUUID().toString();
        Integer number = jdbc.queryForObject("SELECT COALESCE(MAX(version_no),0)+1 FROM " + table(domain, "version") + " WHERE document_id=?", Integer.class, documentId);
        jdbc.update("INSERT INTO " + table(domain, "media") + " (id,bytes) VALUES (?,?)", version, bytes);
        insert(domain, "version", JSONObject.of("id", version, "document_id", documentId, "filename", required(body, "filename"), "mime", body.getString("mime"),
            "file_hash", hash, "chunking_json", chunking, "media_ref", version, "version_no", number, "parse_revision", 0, "processing_state", "registered", "state", "draft", "created_by", user.getId(), "created_at", now));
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
        return parsed(domain, body, user, lang, required(body, "run_ref"));
    }

    private Object parsed(String domain, JSONObject body, User user, String lang, String runRef) {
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
                // Reuse parsed evidence when retrying a failed downstream step.
                if (count > 0 && Set.of("registered", "failed").contains(String.valueOf(ver.get("processing_state"))))
                    jdbc.update("UPDATE " + table(domain, "version") + " SET processing_state='parsed',processing_error_code=NULL WHERE id=?", version);
                return JSONObject.of("version_id", version, "passages", count);
            }
            if (!body.containsKey("parser_version")) throw new IllegalStateException("Parsed evidence is missing");
        }
        if (revision <= ((Number) ver.get("parse_revision")).intValue()) throw new IllegalArgumentException("Parse revision must advance");
        var doc = one(domain, "document", document);
        var rows = body.getJSONArray("passages");
        if (rows == null || rows.isEmpty() || rows.size() > 100000) throw new IllegalArgumentException("Invalid passage collection");
        int ordinal = 0;
        for (Object item : rows) {
            var row = JSONObject.from(item); String text = required(row, "text");
            if (body.getBooleanValue("parse_source") && row.getJSONObject("image") != null) {
                var image = row.getJSONObject("image");
                String imageId = required(row, "id") + "_image";
                jdbc.update("INSERT INTO " + table(domain, "media") + " (id,bytes) VALUES (?,?) ON CONFLICT (id) DO NOTHING",
                    imageId, java.util.Base64.getDecoder().decode(image.getString("bytes")));
                row.put("image_ref", imageId); row.put("image_mime", image.getString("mime"));
                row.put("description_state", "pending");
            }
            insert(domain, "passage", JSONObject.of("id", required(row, "id"), "space_id", doc.get("space_id"), "document_id", document, "version_id", version,
                "parse_revision", revision, "ordinal", ordinal++, "text", text, "content_hash", digest(text), "heading_path", JSON.toJSONString(row.getOrDefault("heading_path", List.of())),
                "location", JSON.toJSONString(row.get("location")), "lineage_id", row.getString("lineage_id"), "kind", row.getOrDefault("kind", "text"), "structure_json", JSON.toJSONString(row.get("structure")),
                "image_ref", body.getBooleanValue("parse_source") ? row.getString("image_ref") : null,
                "image_mime", body.getBooleanValue("parse_source") ? row.getString("image_mime") : null,
                "description_state", body.getBooleanValue("parse_source") ? row.getString("description_state") : null,
                "parent_id", body.getBooleanValue("parse_source") ? row.get("parent_id") : null,
                "retrieval_text", body.getBooleanValue("parse_source") ? row.get("retrieval_text") : null,
                "retrieval_enabled", body.getBooleanValue("parse_source") ? row.get("retrieval_enabled") : null,
                "labels", doc.get("labels")));
        }
        if (doc.get("current_version_id") != null && !version.equals(doc.get("current_version_id"))) {
            var previous = passageRows(domain, String.valueOf(doc.get("current_version_id")), ((Number) doc.get("current_parse_revision")).intValue());
            var current = passageRows(domain, version, revision);
            for (var match : EpistemeLineage.match(previous, current))
                jdbc.update("UPDATE " + table(domain, "passage") + " SET lineage_id=? WHERE id=?", match.before().get("lineage_id"), match.after().get("id"));
        }
        jdbc.update("UPDATE " + table(domain, "version") + " SET parse_revision=?,parser_version=?,processing_state='parsed',processing_error_code=NULL,run_ref=?,quality_json=? WHERE id=?",
            revision, required(body, "parser_version"), runRef,
            body.getBooleanValue("parse_source") ? JSON.toJSONString(body.get("quality")) : null, version);
        return JSONObject.of("version_id", version, "passages", rows.size());
    }

    private Object extractVersion(String domain, JSONObject body, User user) {
        String version = required(body, "version_id");
        var current = lockVersion(domain, required(body, "document_id"), version);
        String state = (String) current.get("processing_state");
        boolean reextract = body.getBooleanValue("reextract");
        boolean retry = body.getBooleanValue("retry_enhancement");
        if (retry && (!"indexed".equals(state) || !Set.of("failed", "restricted").contains(String.valueOf(current.get("enhancement_state")))))
            throw new IllegalArgumentException("The indexed version has no failed enhancement to retry");
        if (!reextract && !retry && ("extracted".equals(state) || "completed".equals(current.get("enhancement_state")))) return JSONObject.of("version_id", version, "duplicate", true);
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
        } else if (!retry && !Set.of("parsed", "indexed").contains(state)) throw new IllegalArgumentException("Version is not ready to extract");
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
        jdbc.update("UPDATE " + table(domain, "version")
            + " SET processing_state=CASE WHEN processing_state='indexed' THEN 'indexed' ELSE 'extracted' END,"
            + " processing_error_code=NULL,enhancement_state='completed',model_snapshot=?,run_ref=COALESCE(?,run_ref) WHERE id=?",
            snapshot, retry ? null : body.getString("run_ref"), version);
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
            if ("offline".equals(original.get("state")) && !body.getBooleanValue("reactivate")) throw refusal(lang, "EPISTEME_DOCUMENT_OFFLINE");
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
            authority.require(user, "episteme_document", String.valueOf(passage.get("document_id")));
            if (spaceAccess != null) spaceAccess.requireEvidenceScope(user, required(body, "space_id"),
                    String.valueOf(passage.get("document_id")), String.valueOf(passage.get("space_id")));
            else if (!required(body, "space_id").equals(passage.get("space_id")))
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
