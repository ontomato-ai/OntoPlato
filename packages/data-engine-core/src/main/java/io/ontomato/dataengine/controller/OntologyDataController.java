package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dataAdapter.DataBatchResult;
import io.ontomato.dataengine.dataAdapter.DataRelationEdge;
import io.ontomato.dataengine.dataAdapter.SchemaMaterializationResult;
import io.ontomato.dataengine.dataAdapter.SchemaMigration;
import io.ontomato.dataengine.schedules.ScheduleJson;
import io.ontomato.dataengine.service.OntologyDataService;
import io.ontomato.dataengine.service.OntologyModelException;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.http.HttpServletRequest;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import org.apache.logging.log4j.ThreadContext;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.server.ResponseStatusException;

/**
 * Explicit schema-operation and data-ingestion HTTP boundary.
 *
 * <p>User-facing materialization and migration require the ontology-model change permission.
 * Bulk ingestion is an internal service boundary authenticated by the shared workbench service
 * token and always takes its domain from the request; it never accepts raw SQL or connection
 * credentials.</p>
 */
@Owned
@RestController
public class OntologyDataController {

	public record MaterializeRequest(String domainId, List<String> classNames, List<String> relationshipNames) {
	}

	public record MigrationOperation(String kind, String className, String attributeName,
			String newName, String newType) {
		SchemaMigration.Operation toOperation() {
			return new SchemaMigration.Operation(SchemaMigration.Kind.parse(kind), className, attributeName,
					newName, newType);
		}
	}

	public record MigrateRequest(String domainId, List<MigrationOperation> operations) {
	}

	public record ObjectBatchRequest(String domainId, String className, List<Map<String, Object>> objects) {
	}

	public record ObjectDeleteRequest(String domainId, String className, List<Map<String, Object>> keys) {
	}

	public record RelationBatchRequest(String domainId, List<DataRelationEdge> relations) {
	}

	private final OntologyDataService service;
	private final WorkbenchServiceAuthentication workbench;

	public OntologyDataController(OntologyDataService service, WorkbenchServiceAuthentication workbench) {
		this.service = service;
		this.workbench = workbench;
	}

	@PostMapping("/ontology/data/materialize")
	@io.ontomato.dataengine.service.authorization.ManagementEndpoint(
			OntologyModelController.Operations.CHANGE)
	public SchemaMaterializationResult materialize(@RequestBody MaterializeRequest body) {
		User user = SystemUtils.getCurUser();
		return service.materialize(domain(user, body.domainId()), body.classNames(),
				body.relationshipNames(), user);
	}

	@PostMapping("/ontology/data/migrate")
	@io.ontomato.dataengine.service.authorization.ManagementEndpoint(
			OntologyModelController.Operations.CHANGE)
	public SchemaMigration.Result migrate(@RequestBody MigrateRequest body) {
		User user = SystemUtils.getCurUser();
		List<SchemaMigration.Operation> operations = body.operations() == null ? List.of()
				: body.operations().stream().map(MigrationOperation::toOperation).toList();
		return service.migrate(domain(user, body.domainId()), operations, user);
	}

	@PostMapping("/internal/ontology/data/materialize")
	public SchemaMaterializationResult materializeForService(@RequestBody MaterializeRequest body,
			HttpServletRequest request) {
		workbench.authenticate(request);
		return service.materializeForService(requiredDomain(body.domainId()),
				body.classNames(), body.relationshipNames());
	}

	@PostMapping("/internal/ontology/data/migrate")
	public SchemaMigration.Result migrateForService(@RequestBody MigrateRequest body,
			HttpServletRequest request) {
		workbench.authenticate(request);
		List<SchemaMigration.Operation> operations = body.operations() == null ? List.of()
				: body.operations().stream().map(MigrationOperation::toOperation).toList();
		return service.migrateForService(requiredDomain(body.domainId()), operations);
	}

	@PostMapping("/internal/ontology/data/objects/upsert")
	public DataBatchResult upsertObjects(@RequestBody ObjectBatchRequest body, HttpServletRequest request) {
		workbench.authenticate(request);
		return service.upsertObjectsForService(requiredDomain(body.domainId()),
				body.className(), body.objects());
	}

	@PostMapping("/internal/ontology/data/objects/delete")
	public DataBatchResult deleteObjects(@RequestBody ObjectDeleteRequest body, HttpServletRequest request) {
		workbench.authenticate(request);
		return service.deleteObjectsForService(requiredDomain(body.domainId()),
				body.className(), body.keys());
	}

	@PostMapping("/internal/ontology/data/relations/upsert")
	public DataBatchResult upsertRelations(@RequestBody RelationBatchRequest body, HttpServletRequest request) {
		workbench.authenticate(request);
		return service.upsertRelationsForService(requiredDomain(body.domainId()), body.relations());
	}

	@PostMapping("/internal/ontology/data/relations/delete")
	public DataBatchResult deleteRelations(@RequestBody RelationBatchRequest body, HttpServletRequest request) {
		workbench.authenticate(request);
		return service.deleteRelationsForService(requiredDomain(body.domainId()), body.relations());
	}

	private static String domain(User user, String requested) {
		if (user == null) {
			throw new OntologyModelException(403, "FORBIDDEN", "Permission denied", Map.of());
		}
		if (requested == null || requested.isBlank()) {
			return user.getDomainId();
		}
		if (!requested.equals(user.getDomainId())) {
			throw new OntologyModelException(403, "FORBIDDEN", "The user's business domain changed", Map.of());
		}
		return requested;
	}

	private static String requiredDomain(String domainId) {
		if (domainId == null || domainId.isBlank()) {
			throw new OntologyModelException(422, "INVALID_DATA_OPERATION",
					"domainId is required", Map.of());
		}
		return domainId.trim();
	}

	@ExceptionHandler(OntologyModelException.class)
	public ResponseEntity<Map<String, Object>> refused(OntologyModelException refusal) {
		return ResponseEntity.status(refusal.status()).body(error(refusal.code(), refusal.getMessage(),
				refusal.details()));
	}

	@ExceptionHandler(HttpMessageNotReadableException.class)
	public ResponseEntity<Map<String, Object>> invalidBody(HttpMessageNotReadableException ignored) {
		return ResponseEntity.badRequest().body(error("INVALID_REQUEST", "Invalid request", Map.of()));
	}

	@ExceptionHandler(IllegalArgumentException.class)
	public ResponseEntity<Map<String, Object>> invalidOperation(IllegalArgumentException failure) {
		return ResponseEntity.unprocessableEntity().body(error("INVALID_DATA_OPERATION",
				Objects.requireNonNullElse(failure.getMessage(), "Invalid data operation"), Map.of()));
	}

	@ExceptionHandler(ResponseStatusException.class)
	public ResponseEntity<Map<String, Object>> statusFailure(ResponseStatusException failure) {
		int status = failure.getStatusCode().value();
		String code = status == 403 ? "FORBIDDEN" : status == 400 ? "INVALID_REQUEST" : "REQUEST_FAILED";
		return ResponseEntity.status(status).body(error(code,
				Objects.requireNonNullElse(failure.getReason(), "Request refused"), Map.of()));
	}

	@ExceptionHandler(Exception.class)
	public ResponseEntity<Map<String, Object>> failure(Exception ignored) {
		return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
				.body(error("INTERNAL_ERROR", "Ontology data service unavailable", Map.of()));
	}

	private static Map<String, Object> error(String code, String message, Map<String, Object> details) {
		var error = ScheduleJson.object("code", code, "message", message);
		if (details != null) {
			details.forEach((key, value) -> error.set(key, ScheduleJson.JSON.valueToTree(value)));
		}
		return Map.of("error", error, "correlationId",
				java.util.Objects.toString(ThreadContext.get("correlationId"), "ontology"));
	}
}
