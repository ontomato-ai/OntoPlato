package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONArray;
import io.ontomato.dataengine.core.bean.User;
import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.UUID;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.beans.factory.annotation.Autowired;
import io.ontomato.dataengine.service.OntologyModelService;
import io.ontomato.dataengine.service.ActionService;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import org.springframework.stereotype.Component;

/** Durable derived knowledge is written only inside the parent admitted Action transaction. */
@Component
public class EpistemeKnowledgeOperations {
    public static final List<String> OPERATIONS = List.of("save-qa", "review-qa", "save-article", "save-evaluation", "save-evaluation-run", "review-feedback", "save-proposal", "review-proposal", "apply-schema-proposal", "adopt-proposal", "adopt-claim");
    private final JdbcTemplate jdbc;
    private final EpistemeAuthority authority;
    @Autowired private ManagementRequestAccess management;
    @Autowired private OntologyModelService model;
    @Autowired private EpistemeReadService reads;
    @Autowired private EpistemeSchema schema;
    @Autowired private EpistemeSpaceAccess spaceAccess;
    @Autowired private org.springframework.transaction.PlatformTransactionManager transactions;
    @Autowired private io.ontomato.dataengine.service.WorkflowService businessWorkflows;
    @org.springframework.beans.factory.annotation.Value("${ONTOPRAXIS_BASE_URL:http://praxis:18600}")
    private String praxisUrl;
    @Autowired @org.springframework.context.annotation.Lazy private ActionService businessActions;
    @org.springframework.beans.factory.annotation.Value("${EPISTEME_ADOPTION_ACTIONS:[]}")
    private String adoptionActions = "[]";
    @org.springframework.beans.factory.annotation.Value("${EPISTEME_MODEL_COAUTHORING:false}")
    private boolean modelCoauthoring;
    @org.springframework.beans.factory.annotation.Value("${EPISTEME_FACT_ADOPTION:false}")
    private boolean factAdoption;

    public boolean available(String operation) {
        return switch (operation) {
            case "apply-schema-proposal" -> modelCoauthoring;
            case "adopt-proposal", "adopt-claim" -> factAdoption;
            case "save-proposal", "review-proposal" -> modelCoauthoring || factAdoption;
            default -> true;
        };
    }
    public EpistemeKnowledgeOperations(JdbcTemplate jdbc, EpistemeAuthority authority) { this.jdbc = jdbc; this.authority = authority; }

    public Object execute(String operation, JSONObject body, User user) {
        String domain = user.getDomainId();
        String space = required(body, "space_id");
        authority.require(user, "episteme_space", space);
        if (!available(operation)) throw new IllegalArgumentException("The Episteme extension is disabled");
        if (operation.equals("adopt-claim")) return adoptClaim(body, user, space);
        if (operation.equals("review-proposal") || operation.equals("apply-schema-proposal") || operation.equals("adopt-proposal"))
            return reviewProposal(operation, body, user, space);
        if (operation.equals("review-feedback") || operation.equals("review-qa")) {
            String kind = operation.equals("review-qa") ? "qa" : "feedback";
            String id = required(body, "id"), state = required(body, "state");
            boolean qa = kind.equals("qa");
            if (!(qa ? List.of("confirmed", "rejected") : List.of("resolved")).contains(state))
                throw new IllegalArgumentException("Invalid review state");
            authority.require(user, "episteme_" + kind, id);
            if (qa) {
                var record = jdbc.queryForMap("SELECT sources_json FROM " + table(domain, kind) + " WHERE id=? AND space_id=? FOR UPDATE", id, space);
                var sources = JSON.parseArray((String) record.get("sources_json"), JSONObject.class);
                if ("confirmed".equals(state) && sources.isEmpty()) throw new IllegalArgumentException("Confirmation requires evidence");
                for (var source : sources) {
                    authority.require(user, "episteme_document", source.getString("document_id"));
                    authority.require(user, "episteme_passage", source.getString("passage_id"));
                }
            }
            if (jdbc.update("UPDATE " + table(domain, kind) + " SET state=?,reviewed_by=? WHERE id=? AND space_id=? AND state='proposed'", state, user.getId(), id, space) != 1)
                throw new IllegalArgumentException("Only pending records can be reviewed");
            return JSONObject.of("id", id, "state", state);
        }
        String kind = switch (operation) {
            case "save-qa" -> "qa"; case "save-article" -> "article";
            case "save-evaluation" -> "evaluation"; case "save-evaluation-run" -> "evaluation_run";
            case "save-proposal" -> "proposal";
            default -> throw new IllegalArgumentException("Unknown knowledge operation");
        };
        var row = new JSONObject();
        row.put("id", body.getString("id") == null ? UUID.randomUUID().toString() : body.getString("id"));
        row.put("space_id", space); row.put("created_by", user.getId()); row.put("created_at", Instant.now().toString());
        var ids = body.getList("passage_ids", String.class);
        if (ids == null) ids = List.of();
        if (ids.size() > 100) throw new IllegalArgumentException("Too many evidence references");
        var labels = new LinkedHashSet<String>();
        var inherited = jdbc.queryForObject("SELECT labels FROM " + table(domain, "space") + " WHERE id=?", String.class, space);
        if (inherited != null) labels.addAll(JSON.parseArray(inherited, String.class));
        var sources = new ArrayList<JSONObject>();
        var evidenceText = new ArrayList<String>();
        for (String id : new LinkedHashSet<>(ids)) {
            authority.require(user, "episteme_passage", id);
            var passage = jdbc.queryForMap("SELECT space_id,document_id,version_id,content_hash,labels,text FROM " + table(domain, "passage") + " WHERE id=?", id);
            authority.require(user, "episteme_document", String.valueOf(passage.get("document_id")));
            if (spaceAccess != null) spaceAccess.requireEvidenceScope(user, space,
                    String.valueOf(passage.get("document_id")), String.valueOf(passage.get("space_id")));
            else if (!space.equals(passage.get("space_id"))) throw new IllegalArgumentException("Evidence belongs to another space");
            evidenceText.add(java.util.Objects.toString(passage.get("text"), ""));
            if (passage.get("labels") instanceof String text) labels.addAll(JSON.parseArray(text, String.class));
            sources.add(JSONObject.of("passage_id", id, "document_id", passage.get("document_id"), "version_id", passage.get("version_id"), "content_hash", passage.get("content_hash")));
        }
        row.put("labels", JSON.toJSONString(labels)); row.put("sources_json", JSON.toJSONString(sources));
        switch (kind) {
            case "qa" -> {
                row.put("question", required(body, "question")); row.put("answer", required(body, "answer"));
                row.put("route", required(body, "route")); row.put("state", ids.isEmpty() ? "unanswered" : "proposed");
                var facts = body.getJSONArray("fact_sources");
                if (facts != null && !facts.isEmpty()) {
                    if (facts.size() > 4) throw new IllegalArgumentException("Too many fact citations");
                    for (var fact : facts) {
                        var reference = JSONObject.from(fact);
                        UUID.fromString(required(reference, "id"));
                        UUID.fromString(required(reference, "retrieval_id"));
                    }
                    row.put("fact_sources_json", facts.toJSONString()); row.put("state", "recorded");
                }
                row.put("context_json", JSON.toJSONString(body.getOrDefault("context", new JSONObject())));
            }
            case "article" -> {
                if (ids.isEmpty()) throw new IllegalArgumentException("An article requires readable evidence");
                row.put("title", required(body, "title")); row.put("text", required(body, "text")); row.put("state", "current");
                row.put("context_json", JSON.toJSONString(body.getOrDefault("context", new JSONObject())));
                if (body.getString("subject_class") != null) authority.require(user, required(body, "subject_class"), required(body, "subject_id"));
                row.put("subject_class", body.getString("subject_class")); row.put("subject_id", body.getString("subject_id"));
                row.put("human_edited", body.getBooleanValue("human_edited") ? "true" : "false");
                row.put("run_ref", body.getString("run_ref"));
            }
            case "evaluation" -> {
                row.put("question", required(body, "question")); row.put("title", required(body, "title"));
                String mode = body.getString("evidence_mode");
                if (mode != null && !List.of("all", "any").contains(mode)) throw new IllegalArgumentException("Invalid evaluation evidence mode");
                if ("any".equals(mode)) {
                    // Store grouping with authorized source snapshots, preserving legacy strict evaluations.
                    sources.forEach(source -> source.put("alternative_group", "equivalent"));
                    row.put("sources_json", JSON.toJSONString(sources));
                }
                row.put("state", "active");
            }
            case "proposal" -> {
                String proposalKind = required(body, "kind");
                var details = body.getJSONObject("details");
                if (details == null) throw new IllegalArgumentException("Proposal details are required");
                if (proposalKind.equals("instance")) {
                    if (!factAdoption || ids.isEmpty()) throw new IllegalArgumentException("Instance proposal requires the fact extension and evidence");
                    validateInstance(user, details);
                    String quote = required(details, "quote");
                    if (!quote.contains(required(details, "object_id")) || evidenceText.stream().noneMatch(text -> text.contains(quote)))
                        throw new IllegalArgumentException("Proposed identity must appear in its exact evidence quote");
                } else {
                    boolean primitive = List.of("definition", "metric", "workflow", "skill").contains(proposalKind);
                    if (!modelCoauthoring || !primitive && !List.of("type", "property", "relationship").contains(proposalKind)
                        || sources.stream().map(source -> source.getString("document_id")).distinct().count() < (primitive ? 1 : 2))
                        throw new IllegalArgumentException("Schema proposals require the model extension and two independent documents");
                    if (primitive) validatePrimitive(details);
                    else validateSchemaProposal(user, proposalKind, details, space, true);
                }
                row.put("title", required(body, "title"));
                row.put("kind", proposalKind);
                row.put("details_json", details.toJSONString());
                row.put("state", "proposed");
            }
            case "evaluation_run" -> {
                String evaluation = required(body, "evaluation_id"); authority.require(user, "episteme_evaluation", evaluation);
                var original = jdbc.queryForMap("SELECT space_id FROM " + table(domain, "evaluation") + " WHERE id=?", evaluation);
                if (!space.equals(original.get("space_id"))) throw new IllegalArgumentException("Evaluation belongs to another space");
                row.put("evaluation_id", evaluation); row.put("result_json", JSON.toJSONString(body.getJSONObject("result")));
                row.put("state", required(body, "state")); row.put("configuration_json", JSON.toJSONString(body.getJSONObject("configuration")));
            }
        }
        String columns = kind.equals("article") ? "space_id,state,human_edited,context_json" : "space_id";
        var existing = jdbc.queryForList("SELECT " + columns + " FROM " + table(domain, kind) + " WHERE id=? FOR UPDATE", row.get("id"));
        if (!existing.isEmpty()) {
            if (!kind.equals("article") && !kind.equals("evaluation")) throw new IllegalArgumentException("Records are append-only");
            authority.require(user, "episteme_" + kind, row.getString("id"));
            var previous = existing.getFirst();
            if (!space.equals(previous.get("space_id"))) throw new IllegalArgumentException("Record belongs to another space");
            if ("article".equals(kind)) {
                if ("true".equals(previous.get("human_edited")) && !body.getBooleanValue("human_edited"))
                    throw new IllegalArgumentException("An automatically generated article cannot replace a human edit");
                if (!"current".equals(previous.get("state")) || !java.util.Objects.equals(previous.get("context_json"), body.getString("expected_context")))
                    throw new IllegalArgumentException("The article has changed or its sources are stale");
            }
            jdbc.update("DELETE FROM " + table(domain, kind) + " WHERE id=?", row.get("id"));
        }
        var fields = new ArrayList<>(row.keySet());
        jdbc.update("INSERT INTO " + table(domain, kind) + " (" + String.join(",", fields) + ") VALUES ("
            + String.join(",", fields.stream().map(field -> "?").toList()) + ")", fields.stream().map(row::get).toArray());
        return row;
    }
    private void validateInstance(User user, JSONObject details) {
        String type = required(details, "class_name"), key = required(details, "object_id");
        if (key.length() > 200) throw new IllegalArgumentException("An instance identifier may have at most 200 characters");
        if (reads.objectTypes(authority.access(user)).stream().noneMatch(row -> type.equals(row.getString("name"))))
            throw new IllegalArgumentException("Instance proposal requires a visible business type");
    }

    private void validatePrimitive(JSONObject details) {
        required(details, "name"); required(details, "description"); required(details, "content");
        if (details.getString("content").length() > 24000) throw new IllegalArgumentException("Primitive draft is too large");
    }

    private void validateSchemaProposal(User user, String kind, JSONObject details, String space, boolean proposing) {
        String name = required(details, "name");
        if (name.length() > 180 || name.startsWith("episteme_") || name.startsWith("platform:"))
            throw new IllegalArgumentException("Reserved or invalid model name");
        required(details, "description"); required(details, "closest_existing"); required(details, "reuse_reason");
        var types = new ArrayList<>(reads.objectTypes(authority.access(user)));
        if ("bootstrap".equals(details.getString("mode"))) {
            var manager = management.require("ontology-model.change");
            if (!user.getId().equals(manager.getId()) || !user.getDomainId().equals(manager.getDomainId()))
                throw new IllegalArgumentException("Cold start requires the current model administrator");
            String batch = required(details, "batch_id"); UUID.fromString(batch);
            var proposals = reads.query(authority.access(user), "proposal", EpistemeReadService.eq("space_id", space), 10000)
                .stream().map(JSONObject::from).filter(row -> {
                    var candidate = JSON.parseObject(row.getString("details_json"));
                    return batch.equals(candidate.getString("batch_id")) && !List.of("rejected", "stale").contains(row.getString("state"));
                }).toList();
            if (proposing && !model.objectTypes(user.getDomainId(), "zh-CN").stream()
                .allMatch(type -> type.className().startsWith("episteme_") || type.className().startsWith("platform:")))
                throw new IllegalArgumentException("Cold start requires an empty business model");
            if (proposing) {
                for (var proposal : proposals) {
                    var candidate = JSON.parseObject(proposal.getString("details_json"));
                    if ("type".equals(proposal.getString("kind")) && types.stream().noneMatch(type -> candidate.getString("name").equals(type.getString("name"))))
                        types.add(JSONObject.of("name", candidate.getString("name"), "properties", JSONArray.of(JSONObject.of("name", "id"))));
                }
                if (!kind.equals("type")) {
                    String owner = required(details, "class_name");
                    if (types.stream().noneMatch(type -> owner.equals(type.getString("name")))) throw new IllegalArgumentException("Approve or propose the owning type first");
                    if (kind.equals("relationship")) {
                        for (String endpoint : List.of("class_name", "to_class")) {
                            String type = required(details, endpoint), field = required(details, endpoint.equals("class_name") ? "from_field" : "to_field");
                            boolean supported = types.stream().filter(row -> type.equals(row.getString("name")))
                                .anyMatch(row -> row.getJSONArray("properties").stream().map(JSONObject::from).anyMatch(attr -> field.equals(attr.getString("name"))))
                                || proposals.stream().filter(row -> "property".equals(row.getString("kind"))).map(row -> JSON.parseObject(row.getString("details_json")))
                                    .anyMatch(row -> type.equals(row.getString("class_name")) && field.equals(row.getString("name")));
                            if (!supported) throw new IllegalArgumentException("Propose the relationship endpoint fields first");
                        }
                        return;
                    }
                }
            }
        }
        if (kind.equals("type")) {
            if (types.stream().anyMatch(type -> name.equals(type.getString("name")))) throw new IllegalArgumentException("The proposed type already exists");
        } else {
            String type = required(details, "class_name");
            var selected = types.stream().filter(item -> type.equals(item.getString("name"))).findFirst()
                .orElseThrow(() -> new IllegalArgumentException("A visible class is required"));
            if (kind.equals("property")) {
                if (!List.of("varchar", "text", "int", "double", "boolean", "date").contains(required(details, "value_type")))
                    throw new IllegalArgumentException("Invalid model property type");
                if (selected.getJSONArray("properties").stream().map(JSONObject::from).anyMatch(item -> name.equals(item.getString("name"))))
                    throw new IllegalArgumentException("The proposed property already exists");
            } else {
                authority.requireProperty(user, type, required(details, "from_field"));
                authority.requireProperty(user, required(details, "to_class"), required(details, "to_field"));
            }
        }
    }

    private Object reviewProposal(String operation, JSONObject body, User user, String space) {
        String domain = user.getDomainId(), id = required(body, "id");
        authority.require(user, "episteme_proposal", id);
        var proposal = jdbc.queryForMap("SELECT * FROM " + table(domain, "proposal") + " WHERE id=? AND space_id=? FOR UPDATE", id, space);
        var details = JSON.parseObject((String) proposal.get("details_json"));
        String kind = (String) proposal.get("kind");
        boolean instance = kind.equals("instance");
        if (instance ? !factAdoption : !modelCoauthoring) throw new IllegalArgumentException("The Episteme extension is disabled");
        String expected = operation.equals("review-proposal") ? "proposed" : "confirmed";
        if (!expected.equals(proposal.get("state"))) throw new IllegalArgumentException("The proposal state has changed");
        var sources = JSON.parseArray((String) proposal.get("sources_json"), JSONObject.class);
        for (var source : sources) {
            var access = authority.access(user);
            var document = reads.one(access, "document", source.getString("document_id"));
            var passage = reads.one(access, "passage", source.getString("passage_id"));
            if (!"active".equals(document.getString("state")) || !source.getString("version_id").equals(document.getString("current_version_id"))
                || document.getIntValue("current_parse_revision") != passage.getIntValue("parse_revision"))
                throw new IllegalArgumentException("Proposal sources are no longer current");
        }
        String state;
        String applied = null;
        if (operation.equals("review-proposal")) {
            state = required(body, "state");
            if (!List.of("confirmed", "rejected").contains(state)) throw new IllegalArgumentException("Invalid proposal review state");
            if (instance && "confirmed".equals(state)) {
                validateInstance(user, details);
                if (!body.getBooleanValue("identity_reviewed")) throw new IllegalArgumentException("Identity must be reviewed");
                if (existingIdentity(user, required(details, "class_name"), required(details, "object_id")))
                    throw new IllegalArgumentException("An object with this identity already exists");
            }
        } else if (operation.equals("adopt-proposal")) {
            if (!instance) throw new IllegalArgumentException("An instance proposal is required");
            validateInstance(user, details);
            String type = required(details, "class_name"), key = required(details, "object_id");
            if (existingIdentity(user, type, key) && !java.util.Objects.toString(proposal.get("applied_ref"), "").startsWith("pending:"))
                throw new IllegalArgumentException("An object with this identity already exists");
            applied = runBusinessAction(user, type, "__create__", key, details.get("label"), (String) proposal.get("labels"), required(body, "run_ref"), (String) proposal.get("applied_ref"), null);
            if (applied.startsWith("pending:")) state = "confirmed";
            else {
                authority.require(user, type, key);
                mountCreatedIdentity(user, type, key, sources);
                state = "applied";
            }
        } else {
            if (instance) throw new IllegalArgumentException("Instance proposals require an authorized business Action");
            var approver = management.require("ontology-model.change");
            if (!domain.equals(approver.getDomainId()) || !user.getId().equals(approver.getId()))
                throw new IllegalArgumentException("The proposal requires the current approver");
            if (List.of("definition", "metric", "workflow", "skill").contains(kind)) {
                validatePrimitive(details);
                throw new IllegalArgumentException("Creating a capability draft from this proposal is not yet available");
            } else {
                validateSchemaProposal(user, kind, details, space, false);
                applied = applyModelProposal(kind, details, approver);
            }
            state = "applied";
        }
        jdbc.update("UPDATE " + table(domain, "proposal") + " SET state=?,reviewed_by=?,applied_ref=? WHERE id=?", state, user.getId(), applied, id);
        return JSONObject.of("id", id, "state", state, "applied_ref", applied);
    }

    private void mountCreatedIdentity(User user, String type, String key, List<JSONObject> sources) {
        String domain = user.getDomainId();
        for (var source : sources) {
            var passage = reads.one(authority.access(user), "passage", source.getString("passage_id"));
            int start = passage.getString("text").indexOf(key);
            if (start < 0) continue;
            String id = UUID.nameUUIDFromBytes((type + ":" + key + ":" + passage.getString("id")).getBytes(java.nio.charset.StandardCharsets.UTF_8)).toString();
            jdbc.update("INSERT INTO " + table(domain, "mention")
                + " (id,document_id,passage_id,target_domain,target_class,target_id,start_offset,end_offset,confidence,state,confirmed_by,labels)"
                + " VALUES (?,?,?,?,?,?,?,?,?,'confirmed',?,?) ON CONFLICT (id) DO NOTHING",
                id, passage.get("document_id"), passage.get("id"), domain, type, key, start, start + key.length(), 1.0, user.getId(), passage.get("labels"));
        }
    }

    private boolean existingIdentity(User user, String type, String key) {
        // Existence checks use the Action's identity discipline, not absence in a partial row scope.
        if (!authority.access(user).permission().isFullData())
            throw new IllegalArgumentException("Identity resolution requires complete data visibility for creation");
        try {
            reads.liveObject(authority.access(user), type, key);
            return true;
        } catch (org.springframework.web.server.ResponseStatusException error) {
            if (error.getStatusCode().value() == 404) return false;
            throw error;
        }
    }

    private Object adoptClaim(JSONObject body, User user, String space) {
        String domain = user.getDomainId(), id = required(body, "id");
        authority.require(user, "episteme_assertion", id);
        var claim = jdbc.queryForMap("SELECT * FROM " + table(domain, "assertion") + " WHERE id=? FOR UPDATE", id);
        if (!"confirmed".equals(claim.get("state")))
            throw new IllegalArgumentException("A confirmed claim is required");
        var access = authority.access(user);
        var passage = reads.one(access, "passage", (String) claim.get("passage_id"));
        var document = reads.one(access, "document", passage.getString("document_id"));
        if (!space.equals(passage.getString("space_id")) || !"active".equals(document.getString("state"))
            || !passage.getString("version_id").equals(document.getString("current_version_id"))
            || document.getIntValue("current_parse_revision") != passage.getIntValue("parse_revision"))
            throw new IllegalArgumentException("Adoption requires current evidence");
        String type = (String) claim.get("subject_class"), key = (String) claim.get("subject_id"), predicate = (String) claim.get("predicate");
        if (claim.get("object_id") != null)
            return adoptRelationship(body, user, claim, type, key, predicate);
        Object value = JSON.parse((String) claim.get("value_json"));
        Object live = readValue(user, type, key, predicate);
        boolean pending = java.util.Objects.toString(claim.get("applied_action_ref"), "").startsWith("pending:");
        if (!equalValue(live, body.get("expected_value")) && !(pending && equalValue(live, value)))
            throw new IllegalArgumentException("The business value changed after review");
        var comparable = jdbc.queryForList("SELECT a.value_json FROM " + table(domain, "assertion")
            + " a JOIN " + table(domain, "passage") + " p ON p.id=a.passage_id JOIN " + table(domain, "document")
            + " d ON d.id=p.document_id WHERE p.space_id=? AND d.state='active' AND d.current_version_id=p.version_id"
            + " AND d.current_parse_revision=p.parse_revision AND a.subject_class=? AND a.subject_id=? AND a.predicate=?"
            + " AND a.state IN ('confirmed','applied') AND a.object_id IS NULL", String.class, space, type, key, predicate);
        if (comparable.stream().anyMatch(raw -> !equalValue(value, JSON.parse(raw))))
            throw new IllegalArgumentException("Confirmed sources disagree; resolve the conflicting claims before adoption");
        String run = required(body, "run_ref");
        String applied = equalValue(live, value) && !pending ? "praxis:" + run + ":evidence-only"
            : runBusinessAction(user, type, predicate, key, value, (String) claim.get("labels"), run, (String) claim.get("applied_action_ref"), null);
        if (applied.startsWith("pending:")) {
            jdbc.update("UPDATE " + table(domain, "assertion") + " SET applied_action_ref=? WHERE id=?", applied, id);
            return JSONObject.of("id", id, "state", "confirmed", "applied_action_ref", applied);
        }
        if (!equalValue(readValue(user, type, key, predicate), value))
            throw new IllegalArgumentException("The Action did not write the confirmed claim");
        jdbc.update("UPDATE " + table(domain, "assertion") + " SET state='applied',evidence_state='current',applied_action_ref=? WHERE id=?", applied, id);
        return JSONObject.of("id", id, "state", "applied", "applied_action_ref", applied);
    }

    private Object adoptRelationship(JSONObject body, User user, Map<String, Object> claim, String type, String key, String predicate) {
        String targetType = (String) claim.get("object_class"), targetId = (String) claim.get("object_id");
        authority.require(user, type, key); authority.require(user, targetType, targetId);
        var access = authority.access(user);
        boolean exists = reads.relationshipExists(access, type, key, predicate, targetType, targetId);
        boolean pending = java.util.Objects.toString(claim.get("applied_action_ref"), "").startsWith("pending:");
        if (!(body.get("expected_value") instanceof Boolean expected) || expected != exists && !(pending && exists))
            throw new IllegalArgumentException("The business relationship changed after review");
        String run = required(body, "run_ref");
        String applied = exists && !pending ? "praxis:" + run + ":evidence-only"
            : runBusinessAction(user, type, predicate, key, targetId, (String) claim.get("labels"), run, (String) claim.get("applied_action_ref"), targetType);
        if (applied.startsWith("pending:")) {
            jdbc.update("UPDATE " + table(user.getDomainId(), "assertion") + " SET applied_action_ref=? WHERE id=?", applied, claim.get("id"));
            return JSONObject.of("id", claim.get("id"), "state", "confirmed", "applied_action_ref", applied);
        }
        if (!reads.relationshipExists(access, type, key, predicate, targetType, targetId))
            throw new IllegalArgumentException("The business Action did not create the confirmed relationship");
        jdbc.update("UPDATE " + table(user.getDomainId(), "assertion") + " SET state='applied',evidence_state='current',applied_action_ref=? WHERE id=?", applied, claim.get("id"));
        return JSONObject.of("id", claim.get("id"), "state", "applied", "applied_action_ref", applied);
    }

    private Object readValue(User user, String type, String key, String predicate) {
        authority.requireProperty(user, type, predicate);
        return reads.liveObject(authority.access(user), type, key).getJSONArray("properties").stream().map(JSONObject::from)
            .filter(property -> predicate.equals(property.getString("name"))).map(property -> property.get("value")).findFirst().orElse(null);
    }

    private static boolean equalValue(Object first, Object second) {
        if (first instanceof Number && second instanceof Number)
            return new java.math.BigDecimal(first.toString()).compareTo(new java.math.BigDecimal(second.toString())) == 0;
        return java.util.Objects.equals(first, second);
    }

    private String runBusinessAction(User user, String type, String predicate, String key, Object value, String labels, String runRef, String previousRef, String targetType) {
        var bindings = JSON.parseArray(adoptionActions, JSONObject.class).stream()
            .filter(binding -> user.getDomainId().equals(binding.getString("domain")) &&
                type.equals(binding.getString("class_name")) && predicate.equals(binding.getString("predicate"))).toList();
        if (bindings.size() != 1) throw new IllegalArgumentException("No unique business Action is configured for this proposal");
        var binding = bindings.getFirst();
        var admittedLabels = binding.getList("labels", String.class);
        var sourceLabels = labels == null ? List.<String>of() : JSON.parseArray(labels, String.class);
        if (!sourceLabels.isEmpty() && (admittedLabels == null || !admittedLabels.containsAll(sourceLabels)))
            throw new IllegalArgumentException("The target classification does not cover the source labels");
        String actionId = required(binding, "action_id");
        var action = businessActions.queryById(actionId);
        if (action == null || !user.getDomainId().equals(action.getDomainId()) || !Action.STATUS_PUBLISHED.equals(action.getStatus())
            || Action.ORIGIN_SYSTEM.equals(action.getOrigin()) || action.getFunction() == null ||
            !new java.util.HashSet<>(targetType == null ? List.of(type) : List.of(type, targetType))
                .equals(new java.util.HashSet<>(action.getFunction().getFrozenWriteClasses() == null ? List.of() : action.getFunction().getFrozenWriteClasses())))
            throw new IllegalArgumentException("The business Action does not have a matching published write scope");
        String keyParameter = required(binding, "key_parameter"), valueParameter = required(binding, "value_parameter");
        if (action.getTarget() != null && (!type.equals(action.getTarget().className()) || !keyParameter.equals(action.getTarget().keyParameter())))
            throw new IllegalArgumentException("The Action target does not match the proposal");
        if (keyParameter.equals(valueParameter)) throw new IllegalArgumentException("Action parameters must be distinct");
        var parameters = JSONObject.of(keyParameter, key, valueParameter, value);
        if (!Action.APPROVAL_AUTO.equals(action.getApprovalMode()))
            return approvedBusinessWorkflow(user, binding, action, parameters, previousRef);
        try {
            String token = callerToken();
            var permission = authority.access(user).permission();
            var execution = new org.springframework.transaction.support.TransactionTemplate(transactions);
            // The runtime callback must see the newly issued execution grant in its separate request.
            execution.setPropagationBehavior(org.springframework.transaction.TransactionDefinition.PROPAGATION_NOT_SUPPORTED);
            var result = execution.execute(status -> {
                try {
                    return businessActions.execute(actionId, parameters, "zh-CN", user, permission, 2,
                        ExecutionTarget.LIVE, new Standalone(), io.ontomato.dataengine.service.ActionCallerCredential.ofToken(token));
                } catch (RuntimeException error) { throw error; }
                catch (Exception error) { throw new IllegalStateException("The business Action could not be completed", error); }
            });
            if (result == null || result.getError() != null && !result.getError().isBlank()) throw new IllegalArgumentException("The business Action failed");
            return "praxis:" + runRef + ":action:" + actionId;
        } catch (RuntimeException error) {
            throw error;
        } catch (Exception error) {
            throw new IllegalStateException("The business Action could not be completed", error);
        }
    }

    private String approvedBusinessWorkflow(User user, JSONObject binding, Action action, JSONObject parameters, String previousRef) {
        String workflow = required(binding, "workflow_id");
        var active = businessWorkflows.queryActiveById(workflow, user.getDomainId());
        if (active == null) throw new IllegalArgumentException("The business approval workflow is unavailable");
        var selected = active.getSteps().stream().filter(step -> action.getId().equals(step.getActionId())).toList();
        if (selected.size() != 1 || !"execute".equals(selected.getFirst().getActionType()))
            throw new IllegalArgumentException("The business approval workflow must contain the matched Action once as an execution step");
        int number = selected.getFirst().getStepNo();
        if (previousRef == null || !previousRef.startsWith("pending:")) {
            var target = action.getTarget();
            var body = JSONObject.of("workflowId", workflow, "requester", user.getId(), "auto", true,
                "inputs", JSONObject.of("s" + number, parameters), "goalText", action.getName());
            if (target != null) body.put("actsOn", List.of(JSONObject.of("targetClass", target.className(), "targetId", target.key(parameters))));
            var run = praxis(user, "/runs", body);
            return "pending:" + run.getString("id");
        }
        String id = UUID.fromString(previousRef.substring(8)).toString();
        var run = praxis(user, "/runs/" + id, null);
        if (!("workflow:" + workflow).equals(run.getString("templateRef"))) throw new IllegalArgumentException("The approval workflow reference changed");
        if (!"completed".equals(run.getString("status"))) throw new IllegalArgumentException("Complete the business Action approval in the workbench inbox first");
        var steps = run.getJSONArray("steps").stream().map(JSONObject::from).toList();
        var executed = steps.stream().filter(step -> ("s" + number).equals(step.getString("stepRef"))
            && ("action:" + action.getId()).equals(step.getString("capabilityRef")) && "done".equals(step.getString("status"))).findFirst()
            .orElseThrow(() -> new IllegalArgumentException("The approved Action execution is missing"));
        var submitted = executed.getJSONObject("input");
        if (submitted == null || parameters.entrySet().stream().anyMatch(entry -> !equalValue(entry.getValue(), submitted.get(entry.getKey()))))
            throw new IllegalArgumentException("The approved parameters differ from the proposal");
        var decision = executed.getJSONObject("decision");
        if (!"human".equals(executed.getString("decider")) || decision == null || !"approve".equals(decision.getString("verdict")))
            throw new IllegalArgumentException("The business Action requires a human approval");
        if (Action.APPROVAL_TWO_KEYS.equals(action.getApprovalMode())) {
            long reviewers = steps.stream().filter(step -> "done".equals(step.getString("status")) && "human".equals(step.getString("decider")))
                .map(step -> step.getJSONObject("decision")).filter(review -> review != null && "approve".equals(review.getString("verdict")))
                .map(review -> review.getString("decider")).filter(java.util.Objects::nonNull).distinct().count();
            if (reviewers < 2) throw new IllegalArgumentException("This Action requires two distinct approvers");
        }
        return "praxis:" + id + ":action:" + action.getId();
    }

    JSONObject ingestionRun(User user, String runId) {
        return praxis(user, "/runs/" + UUID.fromString(runId), null);
    }

    private JSONObject praxis(User user, String path, JSONObject body) {
        try {
            var request = java.net.http.HttpRequest.newBuilder(java.net.URI.create(praxisUrl.replaceAll("/$", "") + path))
                .timeout(java.time.Duration.ofSeconds(60)).header("Content-Type", "application/json")
                .header("tk", callerToken()).header("X-Ontomato-Domain-Id", user.getDomainId());
            if (body == null) request.GET(); else request.POST(java.net.http.HttpRequest.BodyPublishers.ofString(body.toJSONString()));
            var response = java.net.http.HttpClient.newHttpClient().send(request.build(), java.net.http.HttpResponse.BodyHandlers.ofString());
            if (response.statusCode() < 200 || response.statusCode() >= 300)
                throw new IllegalArgumentException("The business approval workflow refused the request");
            return JSON.parseObject(response.body());
        } catch (InterruptedException error) {
            Thread.currentThread().interrupt();
            throw new IllegalStateException("Business approval was interrupted", error);
        } catch (java.io.IOException error) {
            throw new IllegalStateException("Business approval is unavailable", error);
        }
    }

    private String callerToken() {
        var attributes = org.springframework.web.context.request.RequestContextHolder.getRequestAttributes();
        if (!(attributes instanceof org.springframework.web.context.request.ServletRequestAttributes current))
            throw new IllegalArgumentException("A current approver credential is required");
        var request = current.getRequest();
        String token = request.getHeader("tk");
        String authorization = request.getHeader("Authorization");
        if ((token == null || token.isBlank()) && authorization != null && authorization.regionMatches(true, 0, "Bearer ", 0, 7))
            token = authorization.substring(7).trim();
        if (token == null || token.isBlank())
            throw new IllegalArgumentException("Sign in with a user token to execute the business Action");
        return token;
    }

    private String applyModelProposal(String kind, JSONObject details, User user) {
        String name = required(details, "name"), description = required(details, "description");
        String label = java.util.Objects.toString(details.get("label"), name);
        return switch (kind) {
            case "type" -> {
                schema.provisionProposedType(user.getDomainId(), name);
                yield model.createObjectType(new OntologyModelService.ObjectTypeCreate(name, "id", label, description), user, "zh-CN").className();
            }
            case "property" -> {
                String type = required(details, "class_name");
                String valueType = required(details, "value_type");
                schema.provisionProposedProperty(user.getDomainId(), type, name, valueType);
                model.createAttribute(type, new OntologyModelService.AttributeCreate(name, label, valueType, description, true, false, false), user, "zh-CN");
                yield type + "." + name;
            }
            case "relationship" -> model.createRelationship(new OntologyModelService.RelationshipCreate(name, required(details, "class_name"),
                required(details, "to_class"), description, required(details, "from_field"), required(details, "to_field")), user, "zh-CN").relationship();
            default -> throw new IllegalArgumentException("Invalid schema proposal kind");
        };
    }

    private String table(String domain, String kind) { return EpistemeSchema.table(domain, "episteme_" + kind); }
    private String required(JSONObject input, String key) {
        String value = input.getString(key);
        if (value == null || value.isBlank() || value.length() > 100000) throw new IllegalArgumentException("Invalid " + key);
        return value;
    }
}
