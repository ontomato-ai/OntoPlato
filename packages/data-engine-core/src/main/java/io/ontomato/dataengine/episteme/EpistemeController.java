package io.ontomato.dataengine.episteme;

import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.dao.ActionDao;
import java.io.IOException;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.bind.annotation.RequestBody;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.QueryAccessService;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.http.ResponseEntity;
import org.springframework.http.MediaType;
import org.springframework.http.HttpStatus;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpRange;
import org.springframework.web.server.ResponseStatusException;

/** Installs the knowledge package; application requests execute its registered Actions. */
@RestController
@Owned
public class EpistemeController {
    @Component
    static class Operations implements ManagementOperations.Contributor {
        @Override public List<ManagementOperations.Operation> managementOperations() {
            return List.of(new ManagementOperations.Operation("episteme.install", "Install Episteme knowledge package", ManagementOperations.Access.CHANGE));
        }
    }
    @org.springframework.beans.factory.annotation.Autowired private EpistemeSpaceAccess spaceAccess;
    @org.springframework.beans.factory.annotation.Autowired private EpistemeDocumentLifecycle documentLifecycle;
    private final EpistemeSchema schema;
    private final EpistemeActions actions;
    private final SaTokenIdentityService identity;
    private final ActionAuthorization authorization;
    private final ActionDao actionDao;
    private final EpistemeReadService reads;
    private final QueryAccessService queryAccess;
    private final EpistemeWorkflow workflow;
    private final JdbcTemplate jdbc;
    private final EpistemeAuthority authority;
    private final EpistemeGovernance governance;
    @org.springframework.beans.factory.annotation.Autowired private LangService langService;

    public EpistemeController(EpistemeSchema schema, EpistemeActions actions, SaTokenIdentityService identity,
            ActionAuthorization authorization, ActionDao actionDao, EpistemeReadService reads, QueryAccessService queryAccess, EpistemeWorkflow workflow, JdbcTemplate jdbc, EpistemeAuthority authority, EpistemeGovernance governance) {
        this.schema = schema; this.actions = actions; this.identity = identity; this.authorization = authorization; this.actionDao = actionDao;
        this.reads = reads; this.queryAccess = queryAccess;
        this.workflow = workflow;
        this.jdbc = jdbc;
        this.authority = authority;
        this.governance = governance;
    }

    @PostMapping("/episteme/install")
    @ManagementEndpoint("episteme.install")
    public Map<String, Object> install() {
        identity.requireQueryAccess();
        var user = identity.getCurrentUser();
        schema.install(user.getDomainId());
        var installed = actions.install(user);
        governance.install(user);
        for (String operation : List.of("adopt-claim", "adopt-proposal", "apply-schema-proposal"))
            if (installed.containsKey(operation)) workflow.installApproval(user, operation);
        return Map.of("version", 1, "actions", installed, "classes", EpistemeSchema.TABLES.keySet(), "workflowId", workflow.install(user));
    }

    @PostMapping("/episteme/refresh-model")
    @ManagementEndpoint("episteme.install")
    public Object refreshModel() {
        identity.requireQueryAccess();
        var user = identity.getCurrentUser();
        var drift = schema.inspectDrift(user.getDomainId());
        schema.install(user.getDomainId());
        var installed = actions.install(user);
        governance.reconcile(user.getDomainId(), drift.newlyAddedColumnsByTable());
        for (String operation : EpistemeWorkflow.APPROVAL_OPERATIONS)
            if (installed.containsKey(operation)) workflow.installApproval(user, operation);
        return Map.of("workflowId", workflow.install(user), "classes", EpistemeSchema.TABLES.keySet());
    }

    @GetMapping("/episteme/capabilities")
    public Map<String, String> capabilities() {
        identity.requireQueryAccess();
        var user = identity.getCurrentUser();
        var subject = authorization.subject(user);
        var result = new LinkedHashMap<String, String>();
        for (var operation : actions.enabledOperations()) {
            var id = EpistemeActions.actionId(user.getDomainId(), operation);
            var action = actions.findAction(id);
            if (action != null && actions.supports(action) && authorization.standalone(subject, action, ExecutionTarget.LIVE).admitted())
                result.put(operation, id);
        }
        return result;
    }

    @org.springframework.beans.factory.annotation.Autowired
    private io.ontomato.dataengine.service.authorization.ManagementRequestAccess management;

    @PostMapping("/episteme/access")
    public Map<String, Object> access() {
        identity.requireQueryAccess();
        boolean installed = schema.isInstalled(identity.getCurrentUser().getDomainId());
        boolean canManage = management.systemOrDomainDecisions(List.of("episteme.install"))
            .operations().get("episteme.install").allowed();
        return Map.of("installed", installed, "canManage", canManage,
            "actions", installed ? capabilities() : Map.of());
    }

    @GetMapping("/episteme/configuration")
    public Map<String, Object> configuration() {
        identity.requireQueryAccess();
        var allowed = capabilities();
        var extensionWorkflows = new LinkedHashMap<String, String>();
        for (String operation : List.of("adopt-claim", "adopt-proposal", "apply-schema-proposal"))
            if (allowed.containsKey(operation)) extensionWorkflows.put(operation, EpistemeWorkflow.extensionId(identity.getCurrentUser().getDomainId(), operation));
        return Map.of("workflowId", EpistemeWorkflow.id(identity.getCurrentUser().getDomainId()), "actions", allowed, "extensionWorkflows", extensionWorkflows);
    }

    @org.springframework.beans.factory.annotation.Autowired private EpistemeEvolution evolution;

    @PostMapping("/episteme/reextraction-plan")
    public Object reextractionPlan(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return evolution.reextractionPlan(queryAccess.access(request), JSONObject.from(input).getString("space_id"));
    }

    @PostMapping("/episteme/query")
    public Object query(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var body = JSONObject.from(input);
        String kind = body.getString("kind");
        var rows = reads.query(queryAccess.access(request), kind, body.getJSONObject("condition"), body.getIntValue("limit", 1000));
        if ("space".equals(kind) && spaceAccess != null) {
            var user = queryAccess.access(request).user();
            for (Object value : rows) {
                var row = (JSONObject) value;
                int role = spaceAccess.role(user, row);
                row.put("access_role", switch (role) { case 3 -> "manager"; case 2 -> "contributor"; default -> "reader"; });
                row.put("can_delete", role == 3 && !EpistemeSpaceAccess.isDefaultPersonalSpace(user.getDomainId(), row));
            }
        }
        if ("document".equals(kind) && documentLifecycle != null) {
            var user = queryAccess.access(request).user();
            for (Object value : rows) {
                var row = (JSONObject) value;
                row.put("can_delete", documentLifecycle.canManage(user, row));
            }
        }
        if ("version".equals(kind)) {
            String lang = request.getHeader(ControllerConst.LANG_HEADER_KEY);
            for (int index = 0; index < rows.size(); index++) {
                var row = rows.getJSONObject(index);
                String errorCode = row.getString("processing_error_code");
                if (errorCode != null && errorCode.startsWith("EPISTEME_"))
                    row.put("processing_error", langService.get(lang, "Episteme.errors." + errorCode));
            }
        }
        return rows;
    }

    @PostMapping("/episteme/recycle-bin")
    public Object recycleBin(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return reads.deletedDocuments(queryAccess.access(request), EpistemeReadService.eq("space_id", JSONObject.from(input).getString("space_id")), true);
    }

    @PostMapping("/episteme/document-edit-context")
    public Object documentEditContext(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var access = queryAccess.access(request);
        var user = access.user();
        var body = JSONObject.from(input);
        String id = body.getString("document_id");
        var document = reads.one(access, "document", id);
        spaceAccess.requireDocumentWrite(user, id);
        var version = reads.one(access, "version", body.getString("version_id"));
        if (!id.equals(version.getString("document_id"))) throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        if ((body.getBooleanValue("latest_required") && !java.util.Objects.equals(document.getString("current_version_id"), version.getString("id")))
                || "offline".equals(document.getString("state")))
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Open the latest online document version before editing");
        Integer length = jdbc.queryForObject("SELECT octet_length(bytes) FROM " + EpistemeSchema.table(user.getDomainId(), "episteme_media")
            + " WHERE id=?", Integer.class, version.getString("media_ref"));
        return Map.of("document", document, "version", version, "byte_length", length);
    }

    @PostMapping("/episteme/document-edit-source")
    public Object documentEditSource(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var access = queryAccess.access(request);
        var user = access.user();
        var body = JSONObject.from(input);
        String id = body.getString("document_id");
        var document = reads.one(access, "document", id);
        spaceAccess.requireDocumentWrite(user, id);
        var version = reads.one(access, "version", body.getString("version_id"));
        if (!id.equals(version.getString("document_id"))) throw new ResponseStatusException(HttpStatus.NOT_FOUND);
        if (!java.util.Objects.equals(document.getString("current_version_id"), version.getString("id"))
                || "offline".equals(document.getString("state")))
            throw new ResponseStatusException(HttpStatus.CONFLICT, "Open the latest online document version before editing");
        byte[] bytes = jdbc.queryForObject("SELECT bytes FROM " + EpistemeSchema.table(user.getDomainId(), "episteme_media")
            + " WHERE id=?", (result, rowNum) -> result.getBytes(1), version.getString("media_ref"));
        return Map.of("document", document, "version", version,
            "bytes", java.util.Base64.getEncoder().encodeToString(bytes));
    }

    @PostMapping("/episteme/attribute-document-binding")
    public Object attributeDocumentBinding(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var access = queryAccess.access(request);
        var user = access.user();
        var body = JSONObject.from(input);
        String className = body.getString("class_name");
        String objectId = body.getString("object_id");
        String attributeName = body.getString("attribute_name");
        String operation = body.getString("operation");
        if (className == null || className.isBlank() || objectId == null || objectId.isBlank()
                || attributeName == null || attributeName.isBlank())
            throw new IllegalArgumentException("Object class, object identity, and attribute are required");
        authority.require(user, className, objectId);
        authority.requireProperty(user, className, attributeName);
        var bindingTable = EpistemeSchema.table(user.getDomainId(), "episteme_attribute_document_binding");
        if ("save".equals(operation)) {
            String documentId = body.getString("document_id");
            String spaceId = body.getString("space_id");
            if (documentId == null || documentId.isBlank() || spaceId == null || spaceId.isBlank())
                throw new IllegalArgumentException("Document and knowledge space are required");
            var document = reads.one(access, "document", documentId);
            if (!spaceId.equals(document.getString("space_id")))
                throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Knowledge document unavailable in that space");
            spaceAccess.requireDocumentWrite(user, documentId);
            jdbc.update("INSERT INTO " + bindingTable + " (class_name,object_id,attribute_name,document_id,space_id,created_by) VALUES (?,?,?,?,?,?) "
                    + "ON CONFLICT (class_name,object_id,attribute_name) DO UPDATE SET document_id=EXCLUDED.document_id,space_id=EXCLUDED.space_id,updated_at=now()",
                className, objectId, attributeName, documentId, spaceId, user.getId());
        } else if (!"get".equals(operation)) {
            throw new IllegalArgumentException("Unsupported attribute document binding operation");
        }
        var rows = jdbc.queryForList("SELECT class_name,object_id,attribute_name,document_id,space_id FROM " + bindingTable
            + " WHERE class_name=? AND object_id=? AND attribute_name=?", className, objectId, attributeName);
        if (rows.isEmpty()) return Map.of("linked", false, "class_name", className, "object_id", objectId, "attribute_name", attributeName);
        var row = rows.getFirst();
        String documentId = String.valueOf(row.get("document_id"));
        var document = reads.one(access, "document", documentId);
        var result = new java.util.LinkedHashMap<String, Object>();
        result.put("linked", true); result.put("class_name", className); result.put("object_id", objectId); result.put("attribute_name", attributeName);
        result.put("document_id", documentId); result.put("space_id", row.get("space_id"));
        result.put("title", document.getString("title"));
        return result;
    }

    @PostMapping("/episteme/document-deletion-preview")
    public Object documentDeletionPreview(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return documentLifecycle.preview(queryAccess.access(request), JSONObject.from(input).getString("document_id"), request.getHeader(ControllerConst.LANG_HEADER_KEY));
    }

    @PostMapping("/episteme/search")
    public Object search(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return reads.search(queryAccess.access(request), JSONObject.from(input));
    }

    @PostMapping("/episteme/revalidate")
    public Object revalidate(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return reads.revalidate(queryAccess.access(request), JSONObject.from(input));
    }

    @PostMapping("/episteme/egress")
    public Object egress(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var body = JSONObject.from(input);
        var document = reads.one(queryAccess.access(request), "document", body.getString("document_id"));
        reads.requireEgress(document, "model".equals(body.getString("destination")));
        return Map.of("allowed", true);
    }

    @PostMapping("/episteme/read-capabilities")
    public Object readCapabilities(HttpServletRequest request) { return reads.capabilities(queryAccess.access(request)); }

    @PostMapping("/episteme/object-types")
    public Object objectTypes(HttpServletRequest request) { return reads.objectTypes(queryAccess.access(request)); }

    @PostMapping("/episteme/object-options")
    public Object objectOptions(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var body = JSONObject.from(input);
        return reads.objectOptions(queryAccess.access(request), body.getString("class_name"), body.getString("query") == null ? "" : body.getString("query"), body.getIntValue("limit", 30));
    }

    @PostMapping("/episteme/candidates")
    public Object candidates(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return reads.candidates(queryAccess.access(request), JSONObject.from(input).getString("text"));
    }

    @PostMapping("/episteme/check-object")
    public Object checkObject(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var body = JSONObject.from(input);
        authority.require(queryAccess.access(request).user(), body.getString("class_name"), body.getString("object_id"));
        return Map.of("allowed", true);
    }

    @PostMapping("/episteme/space-egress")
    public Object spaceEgress(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var body = JSONObject.from(input);
        var space = reads.one(queryAccess.access(request), "space", body.getString("space_id"));
        reads.requireEgress(space, "model".equals(body.getString("destination")));
        return Map.of("allowed", true);
    }

    @PostMapping("/episteme/object-coverage")
    public Object objectCoverage(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var access = queryAccess.access(request);
        String space = JSONObject.from(input).getString("space_id");
        reads.one(access, "space", space);
        return reads.objectCoverage(access, space);
    }

    @PostMapping("/episteme/claim-current")
    public Object claimCurrent(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var access = queryAccess.access(request);
        var claim = reads.one(access, "assertion", JSONObject.from(input).getString("id"));
        if (claim.get("object_id") == null) return reads.liveObject(access, claim.getString("subject_class"), claim.getString("subject_id"));
        authority.require(access.user(), claim.getString("subject_class"), claim.getString("subject_id"));
        authority.require(access.user(), claim.getString("object_class"), claim.getString("object_id"));
        return Map.of("relationship", reads.relationshipExists(access, claim.getString("subject_class"), claim.getString("subject_id"),
            claim.getString("predicate"), claim.getString("object_class"), claim.getString("object_id")));
    }

    @PostMapping("/episteme/object-facts")
    public Object objectFacts(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var body = JSONObject.from(input);
        var access = queryAccess.access(request);
        String type = body.getString("class_name"), id = body.getString("object_id");
        var facts = reads.liveObject(access, type, id);
        if (body.getBooleanValue("include_relationships")) facts.put("relationships", reads.neighbors(access, type, id, null));
        return facts;
    }

    @PostMapping("/episteme/object-backlinks")
    public Object objectBacklinks(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var allowed = capabilities();
        return new EpistemeLinks(reads).backlinks(queryAccess.access(request), JSONObject.from(input),
            allowed.containsKey("review"), allowed.containsKey("save-term"));
    }

    @PostMapping("/episteme/document-links")
    public Object documentLinks(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return new EpistemeLinks(reads).documentLinks(queryAccess.access(request), JSONObject.from(input));
    }

    @PostMapping("/episteme/document-graph")
    public Object documentGraph(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return new EpistemeLinks(reads).documentGraph(queryAccess.access(request), JSONObject.from(input));
    }

    @PostMapping("/episteme/object-knowledge")
    public Object objectKnowledge(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var access = queryAccess.access(request); var body = JSONObject.from(input);
        authority.require(access.user(), body.getString("class_name"), body.getString("object_id"));
        var passages = reads.passages(access, body.getString("space_id"), List.of(body.getString("object_id")), body.getString("class_name"));
        var evidence = passages.stream().map(passage -> passage.getString("id")).collect(java.util.stream.Collectors.toSet());
        var assertions = reads.query(access, "assertion", EpistemeReadService.and(EpistemeReadService.eq("subject_class", body.getString("class_name")),
            EpistemeReadService.eq("subject_id", body.getString("object_id"))), 10000).stream().map(JSONObject::from)
            .filter(assertion -> evidence.contains(assertion.getString("passage_id")) && !"rejected".equals(assertion.getString("state"))).toList();
        var properties = new java.util.LinkedHashMap<String, java.util.List<String>>();
        for (Object value : reads.query(access, "mention", EpistemeReadService.and(EpistemeReadService.eq("target_class", body.getString("class_name")),
                EpistemeReadService.eq("target_id", body.getString("object_id")), EpistemeReadService.eq("state", "confirmed")), 10000)) {
            var mention = JSONObject.from(value); String property = mention.getString("property_name");
            if (property != null && !property.isBlank() && evidence.contains(mention.getString("passage_id")))
                properties.computeIfAbsent(property, key -> new java.util.ArrayList<>()).add(mention.getString("passage_id"));
        }
        return Map.of("passages", passages, "documentClaims", assertions, "propertyReferences", properties);
    }

    @PostMapping("/episteme/index/status")
    public Object indexStatus(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return reads.indexStatus(queryAccess.access(request), JSONObject.from(input).getString("space_id"));
    }

    @PostMapping("/episteme/index/rebuild")
    @ManagementEndpoint("episteme.install")
    public Object rebuild(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        return reads.rebuild(queryAccess.access(request), JSONObject.from(input).getString("space_id"));
    }

    @PostMapping("/episteme/index/update")
    public Object updateIndex(@RequestBody Map<String, Object> input, HttpServletRequest request) {
        var access = queryAccess.access(request);
        var action = actions.findAction(EpistemeActions.actionId(access.user().getDomainId(), "register"));
        if (action == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Knowledge package is unavailable");
        authorization.requireExecution(authorization.subject(access.user()), action,
            new io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone(), ExecutionTarget.LIVE);
        return reads.updateIndex(access, JSONObject.from(input).getString("document_id"));
    }

    @GetMapping("/episteme/images/{id}")
    public ResponseEntity<byte[]> image(@PathVariable String id, HttpServletRequest request) {
        var access = queryAccess.access(request);
        var passage = reads.one(access, "passage", id);
        reads.one(access, "document", passage.getString("document_id"));
        reads.one(access, "version", passage.getString("version_id"));
        String ref = passage.getString("image_ref"), mime = passage.getString("image_mime");
        if (ref == null || mime == null || !List.of("image/png", "image/jpeg", "image/webp").contains(mime))
            throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Image is unavailable");
        byte[] bytes = jdbc.queryForObject("SELECT bytes FROM " + EpistemeSchema.table(access.user().getDomainId(), "episteme_media") + " WHERE id=?", byte[].class, ref);
        return ResponseEntity.ok().contentType(MediaType.parseMediaType(mime)).header("Cache-Control", "private, no-store").body(bytes);
    }

    private static final int SOURCE_PASSAGE_PAGE_SIZE = 1000;

    private JSONObject readableSource(QueryAccessService.Access access, String id) {
        var version = reads.one(access, "version", id);
        reads.one(access, "document", version.getString("document_id"));
        var scope = EpistemeReadService.eq("version_id", id);
        var texts = new HashMap<String, String>();
        String after = null;
        while (true) {
            // The permission-aware query returns passages in ID order.
            var filter = after == null ? scope : EpistemeReadService.and(scope,
                JSONObject.of("field", "id", "operator", ">", "value", after));
            var page = reads.query(access, "passage", filter, SOURCE_PASSAGE_PAGE_SIZE);
            for (Object item : page) {
                var row = JSONObject.from(item);
                after = row.getString("id");
                if (after == null || texts.containsKey(after)) throw unreadableSource();
                texts.put(after, row.getString("text"));
            }
            if (page.size() < SOURCE_PASSAGE_PAGE_SIZE) break;
        }
        var raw = jdbc.queryForList("SELECT id,text FROM " + EpistemeSchema.table(access.user().getDomainId(), "episteme_passage") + " WHERE version_id=?", id);
        if (raw.stream().anyMatch(row -> !texts.containsKey(row.get("id")) || !Objects.equals(row.get("text"), texts.get(row.get("id")))))
            throw unreadableSource();
        return version;
    }

    private static ResponseStatusException unreadableSource() {
        return new ResponseStatusException(HttpStatus.FORBIDDEN, "The source contains passages outside your permissions");
    }

    @GetMapping("/episteme/files/{id}")
    public ResponseEntity<byte[]> file(@PathVariable String id, HttpServletRequest request) {
        var access = queryAccess.access(request);
        var version = readableSource(access, id);
        if ("HEAD".equals(request.getMethod())) return ResponseEntity.ok().build();
        byte[] bytes = jdbc.queryForObject("SELECT bytes FROM " + EpistemeSchema.table(access.user().getDomainId(), "episteme_media") + " WHERE id=?", byte[].class, version.getString("media_ref"));
        return ResponseEntity.ok().contentType(MediaType.APPLICATION_OCTET_STREAM)
            .header("Content-Disposition", org.springframework.http.ContentDisposition.attachment().filename(version.getString("filename"), java.nio.charset.StandardCharsets.UTF_8).build().toString())
            .body(bytes);
    }
    private static final int PLAYBACK_CHUNK_BYTES = 1024 * 1024;

    @GetMapping("/episteme/files/{id}/playback")
    public void playback(@PathVariable String id, HttpServletRequest request, HttpServletResponse response) throws IOException {
        var access = queryAccess.access(request);
        var version = readableSource(access, id);
        String filename = version.getString("filename").toLowerCase(java.util.Locale.ROOT);
        int dot = filename.lastIndexOf('.');
        String mime = switch (dot < 0 ? "" : filename.substring(dot + 1)) {
            case "mp3" -> "audio/mpeg";
            case "wav" -> "audio/wav";
            case "m4a" -> "audio/mp4";
            case "mp4" -> "video/mp4";
            case "webm" -> "video/webm";
            default -> throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Media is unavailable");
        };
        String table = EpistemeSchema.table(access.user().getDomainId(), "episteme_media");
        String media = version.getString("media_ref");
        if (media == null) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Media is unavailable");
        var length = jdbc.queryForList("SELECT octet_length(bytes) FROM " + table + " WHERE id=?", Integer.class, media);
        if (length.isEmpty()) throw new ResponseStatusException(HttpStatus.NOT_FOUND, "Media is unavailable");
        int size = length.getFirst();
        response.setHeader(HttpHeaders.ACCEPT_RANGES, "bytes");
        response.setHeader(HttpHeaders.CACHE_CONTROL, "private, no-store");
        boolean head = "HEAD".equals(request.getMethod());
        // A version is immutable, but this response supplies no validator for If-Range.
        String header = head || request.getHeader(HttpHeaders.IF_RANGE) != null ? null : request.getHeader(HttpHeaders.RANGE);
        long start = 0, end = size - 1L;
        if (header != null) {
            try {
                if (header.length() > 128 || size == 0) throw new IllegalArgumentException();
                var ranges = HttpRange.parseRanges(header);
                if (ranges.size() != 1) throw new IllegalArgumentException();
                start = ranges.getFirst().getRangeStart(size);
                end = ranges.getFirst().getRangeEnd(size);
                if (start < 0 || start > end || start >= size) throw new IllegalArgumentException();
            } catch (IllegalArgumentException badRange) {
                response.setStatus(HttpStatus.REQUESTED_RANGE_NOT_SATISFIABLE.value());
                response.setHeader(HttpHeaders.CONTENT_RANGE, "bytes */" + size);
                response.setContentLength(0);
                return;
            }
            response.setStatus(HttpStatus.PARTIAL_CONTENT.value());
            response.setHeader(HttpHeaders.CONTENT_RANGE, "bytes " + start + "-" + end + "/" + size);
        }
        response.setContentType(mime);
        response.setContentLengthLong(end - start + 1);
        if (head) return;

        // PostgreSQL returns only the selected bytes. Do not hold a connection while writing to the player.
        var output = response.getOutputStream();
        for (long offset = start; offset <= end;) {
            int count = (int) Math.min(PLAYBACK_CHUNK_BYTES, end - offset + 1);
            byte[] bytes = jdbc.queryForObject("SELECT substring(bytes FROM ? FOR ?) FROM " + table + " WHERE id=?",
                byte[].class, (int) offset + 1, count, media);
            if (bytes == null || bytes.length != count) throw new IOException("The media source changed while streaming");
            output.write(bytes);
            offset += count;
        }
    }

}
