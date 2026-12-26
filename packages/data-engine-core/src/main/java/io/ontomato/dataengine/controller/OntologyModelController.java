package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementEndpoint;

import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.stream.Stream;

import org.apache.logging.log4j.ThreadContext;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.ResponseEntity;
import org.springframework.http.converter.HttpMessageNotReadableException;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.ServletRequestBindingException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import com.fasterxml.jackson.databind.JsonNode;

import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.schedules.ScheduleJson;
import io.ontomato.dataengine.service.ExecutionTarget;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.OntologyModelException;
import io.ontomato.dataengine.service.OntologyModelReadScope;
import io.ontomato.dataengine.service.OntologyModelService;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.service.OntologyInterfaceService;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceAttributeCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceAttributeUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceAttributeView;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceActionCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceActionUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceActionView;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceImplementationInput;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceImplementationView;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipCreate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceRelationshipView;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceUpdate;
import io.ontomato.dataengine.service.OntologyInterfaceService.InterfaceView;
import io.ontomato.dataengine.dataAdapter.SchemaMaterializationResult;
import io.ontomato.dataengine.service.OntologyDataService;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.OntologyModelService.AttributeCreate;
import io.ontomato.dataengine.service.OntologyModelService.AttributeOption;
import io.ontomato.dataengine.service.OntologyModelService.AttributeUpdate;
import io.ontomato.dataengine.service.OntologyModelService.AttributeView;
import io.ontomato.dataengine.service.OntologyModelService.ClassDeletion;
import io.ontomato.dataengine.service.OntologyModelService.DeletionImpact;
import io.ontomato.dataengine.service.OntologyModelService.FieldLabels;
import io.ontomato.dataengine.service.OntologyModelService.FormDescription;
import io.ontomato.dataengine.service.OntologyModelService.FormRequest;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeCreate;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeUpdate;
import io.ontomato.dataengine.service.OntologyModelService.ObjectTypeView;
import io.ontomato.dataengine.service.OntologyModelService.RelationshipCreate;
import io.ontomato.dataengine.service.OntologyModelService.RelationshipUpdate;
import io.ontomato.dataengine.service.OntologyModelService.RelationshipView;
import io.ontomato.dataengine.service.agent.AgentExecutionScope;
import io.ontomato.dataengine.service.agent.AgentHttpException;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.SystemUtils;
import jakarta.servlet.http.HttpServletRequest;

/**
 * The ontology model's resource interface; every operation is one typed read or one saved rule.
 *
 * <p>Paths are fixed and the identifier travels in the query or the body: the API-permission
 * catalog grants routes by exact path, so a path variable could never be granted to a regular user.</p>
 */
@RestController
@RequestMapping("/ontology/model")
public class OntologyModelController {

    @Component
    static final class Operations implements ManagementOperations.Contributor {
        static final String READ = "ontology-model.read";
        static final String CHANGE = "ontology-model.change";
        @Override
        public java.util.List<ManagementOperations.Operation> managementOperations() {
            return java.util.List.of(
                    new ManagementOperations.Operation(READ, "Read ontology model", ManagementOperations.Access.READ),
                    new ManagementOperations.Operation(CHANGE, "Change ontology model", ManagementOperations.Access.CHANGE));
        }
    }


	public record ObjectTypeUpdateRequest(String className, String showName, String classDesc,
			String owner, String synonyms, String modelTier, Boolean coreLocked, String capabilityTags,
			String lifecycleNotes, String designDecisions) {
		public ObjectTypeUpdateRequest(String className, String showName, String classDesc) {
			this(className, showName, classDesc, null, null, null, null, null, null, null);
		}
	}

	public record ObjectTypeDeleteRequest(String className) {
	}

	public record AttributeCreateRequest(String className, String name, String showName, String type, String attrDesc,
			Boolean enable, Boolean businessKey, Boolean primaryKey, List<AttributeOption> options,
			String owner, String synonyms, String businessValue, String exposureRule, String retirementCondition,
			String designDecisions) {
	}

	public record AttributeUpdateRequest(String className, String name, String showName, String attrDesc,
			Boolean enable, Boolean businessKey, Boolean primaryKey, List<AttributeOption> options,
			String owner, String synonyms, String businessValue, String exposureRule, String retirementCondition,
			String designDecisions) {
		public AttributeUpdateRequest(String className, String name, String showName, String attrDesc,
				Boolean enable, Boolean businessKey) {
			this(className, name, showName, attrDesc, enable, businessKey, null, null,
					null, null, null, null, null, null);
		}
	}

	public record AttributeDeleteRequest(String className, String name) {
	}

	public record PrimaryKeyRequest(String className, String name) {
	}

	public record RelationshipUpdateRequest(String relationship, String desc, String fromField, String toField,
			String owner, String synonyms, String designDecisions) {
	}

	public record RelationshipDeleteRequest(String relationship) {
	}

	public record InterfaceUpdateRequest(String name, String showName, String desc) {
	}

	public record InterfaceDeleteRequest(String name) {
	}

	public record InterfaceAttributeDeleteRequest(String interfaceName, String name) {
	}

	public record InterfaceRelationshipDeleteRequest(String interfaceName, String name) {
	}

	public record InterfaceActionDeleteRequest(String interfaceName, String name) {
	}

	public record InterfaceImplementationDeleteRequest(String interfaceName, String className) {
	}

	private final AgentExecutionScope agentExecutionScope;

	public OntologyModelController(AgentExecutionScope agentExecutionScope) {
		this.agentExecutionScope = agentExecutionScope;
	}

	@Autowired
	private SaTokenIdentityService identityService;

	@Autowired
	private OntologyModelService service;

	@Autowired
	private AdminService adminService;

	@Autowired
	private OntologyInterfaceService interfaceService;

	@Autowired
	private OntologyDataService dataService;

	@ExceptionHandler(Exception.class)
	public ResponseEntity<JsonNode> failure(Exception error) {
		int status = 500;
		String code = "INTERNAL_ERROR";
		String message = "Ontology model service unavailable";
		Map<String, Object> details = Map.of();
		if (error instanceof OntologyModelException refused) {
			status = refused.status();
			code = refused.code();
			message = refused.getMessage();
			details = refused.details();
		} else if (error instanceof AgentHttpException refused) {
			status = refused.status();
			code = refused.code();
			message = refused.getMessage();
		} else if (error instanceof IllegalArgumentException invalid) {
			// The whole-model primary-key check refuses a write while a stored class breaks the rule.
			status = 409;
			code = "MODEL_INVALID";
			message = invalid.getMessage();
		} else if (error instanceof HttpMessageNotReadableException
				|| error instanceof ServletRequestBindingException) {
			status = 400;
			code = "INVALID_REQUEST";
			message = "Invalid request";
		} else if (error instanceof org.springframework.web.ErrorResponse problem) {
			// The ontology model read operation refuses an ungranted reader with 403.
			status = problem.getStatusCode().value();
			code = switch (status) {
				case 403 -> "FORBIDDEN";
				case 404 -> "NOT_FOUND";
				default -> "INVALID_REQUEST";
			};
			message = status == 403 ? "Permission denied" : "Invalid request";
		}
		var detail = ScheduleJson.object("code", code, "message", message);
		details.forEach((key, value) -> detail.set(key, ScheduleJson.JSON.valueToTree(value)));
		return ResponseEntity.status(status)
				.body(ScheduleJson.object("error", detail, "correlationId",
						java.util.Objects.toString(ThreadContext.get("correlationId"), "ontology")));
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping(value = "/object-types", params = "countOnly=true")
	public Map<String, Integer> countObjectTypes(HttpServletRequest request) {
		return countMetadata("objectTypes", request);
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping(value = "/attributes", params = {"countOnly=true", "!className"})
	public Map<String, Integer> countAttributes(HttpServletRequest request) {
		return countMetadata("attributes", request);
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping(value = "/relationships", params = {"countOnly=true", "!className"})
	public Map<String, Integer> countRelationships(HttpServletRequest request) {
		return countMetadata("relationships", request);
	}

	private Map<String, Integer> countMetadata(String field, HttpServletRequest request) {
		User user = SystemUtils.getCurUser();
		var scope = new OntologyModelReadScope(executionTarget(request, user));
		return Map.of("total", scope.countMetadata(service, user.getDomainId()).get(field));
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping("/object-types")
	public List<ObjectTypeView> objectTypes(
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		var scope = new OntologyModelReadScope(executionTarget(executionRequest, user));
		return scope.visibleObjectTypes(service.objectTypes(user.getDomainId(), lang));
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping("/interface-types")
	public List<Map<String, Object>> interfaceTypes(
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		var scope = new OntologyModelReadScope(executionTarget(executionRequest, user));
		Map<String, Object> rule = adminService.getJSONRule(user.getDomainId());
		return OntologyInterfaceRegistry.definitions(rule).stream()
				.<Map<String, Object>>flatMap(definition -> {
					String name = Objects.toString(definition.get("name"), "");
					List<Object> implementations = OntologyInterfaceRegistry.implementations(rule, name).stream()
							.map(implementation -> implementation.get("className"))
							.filter(className -> !scope.applies()
									|| (className instanceof String text && scope.target().classNames().contains(text)))
							.toList();
					if (implementations.isEmpty()) return Stream.empty();
					return Stream.of(Map.of(
							"name", name,
							"showName", Objects.toString(definition.get("showName"), name),
							"desc", Objects.toString(definition.get("desc"), ""),
							"attrs", definition.getOrDefault("attrs", List.of()),
							"relationships", definition.getOrDefault("relationships", List.of()),
							"actionDefs", definition.getOrDefault("actionDefs", List.of()),
							"implementations", implementations));
				})
				.toList();
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping(value = "/interfaces", params = "countOnly=true")
	public Map<String, Integer> countInterfaces() {
		return Map.of("total", interfaceService.interfaces(SystemUtils.getCurUser().getDomainId()).size());
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping("/interfaces")
	public List<InterfaceView> interfaces() {
		return interfaceService.interfaces(SystemUtils.getCurUser().getDomainId());
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface/create")
	public ResponseEntity<InterfaceView> createInterface(@RequestBody InterfaceCreate body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return ResponseEntity.status(201).body(interfaceService.createInterface(body, SystemUtils.getCurUser(), lang));
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface/update")
	public InterfaceView updateInterface(@RequestBody InterfaceUpdateRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.updateInterface(body.name(),
				new InterfaceUpdate(body.showName(), body.desc()), SystemUtils.getCurUser(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface/delete")
	public ResponseEntity<Map<String, Object>> deleteInterface(@RequestBody InterfaceDeleteRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		interfaceService.deleteInterface(body.name(), SystemUtils.getCurUser(), lang);
		return ResponseEntity.ok(Map.of());
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-attribute/create")
	public ResponseEntity<InterfaceAttributeView> createInterfaceAttribute(@RequestBody InterfaceAttributeCreate body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return ResponseEntity.status(201).body(
				interfaceService.createInterfaceAttribute(body, SystemUtils.getCurUser(), lang));
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-attribute/update")
	public InterfaceAttributeView updateInterfaceAttribute(@RequestBody InterfaceAttributeUpdate body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.updateInterfaceAttribute(body, SystemUtils.getCurUser(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-attribute/delete")
	public ResponseEntity<Map<String, Object>> deleteInterfaceAttribute(
			@RequestBody InterfaceAttributeDeleteRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		interfaceService.deleteInterfaceAttribute(body.interfaceName(), body.name(), SystemUtils.getCurUser(), lang);
		return ResponseEntity.ok(Map.of());
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-relationship/create")
	public ResponseEntity<InterfaceRelationshipView> createInterfaceRelationship(
			@RequestBody InterfaceRelationshipCreate body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return ResponseEntity.status(201).body(
				interfaceService.createInterfaceRelationship(body, SystemUtils.getCurUser(), lang));
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-relationship/update")
	public InterfaceRelationshipView updateInterfaceRelationship(
			@RequestBody InterfaceRelationshipUpdate body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.updateInterfaceRelationship(body, SystemUtils.getCurUser(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-relationship/delete")
	public ResponseEntity<Map<String, Object>> deleteInterfaceRelationship(
			@RequestBody InterfaceRelationshipDeleteRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		interfaceService.deleteInterfaceRelationship(body.interfaceName(), body.name(),
				SystemUtils.getCurUser(), lang);
		return ResponseEntity.ok(Map.of());
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping("/interface-actions")
	public List<InterfaceActionView> interfaceActions(@RequestParam String interfaceName,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.interfaceActions(interfaceName, SystemUtils.getCurUser().getDomainId(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-action/create")
	public ResponseEntity<InterfaceActionView> createInterfaceAction(
			@RequestBody InterfaceActionCreate body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return ResponseEntity.status(201).body(
				interfaceService.createInterfaceAction(body, SystemUtils.getCurUser(), lang));
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-action/update")
	public InterfaceActionView updateInterfaceAction(
			@RequestBody InterfaceActionUpdate body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.updateInterfaceAction(body, SystemUtils.getCurUser(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-action/delete")
	public ResponseEntity<Map<String, Object>> deleteInterfaceAction(
			@RequestBody InterfaceActionDeleteRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		interfaceService.deleteInterfaceAction(body.interfaceName(), body.name(),
				SystemUtils.getCurUser(), lang);
		return ResponseEntity.ok(Map.of());
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-implementation/save")
	public InterfaceImplementationView saveInterfaceImplementation(
			@RequestBody InterfaceImplementationInput body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		User user = SystemUtils.getCurUser();
		return interfaceService.createInterfaceImplementation(body, user, lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-implementation/update")
	public InterfaceImplementationView updateInterfaceImplementation(
			@RequestBody InterfaceImplementationInput body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.updateInterfaceImplementation(body, SystemUtils.getCurUser(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/interface-implementation/delete")
	public ResponseEntity<Map<String, Object>> deleteInterfaceImplementation(
			@RequestBody InterfaceImplementationDeleteRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		interfaceService.deleteInterfaceImplementation(body.interfaceName(), body.className(),
				SystemUtils.getCurUser(), lang);
		return ResponseEntity.ok(Map.of());
	}

	@ManagementEndpoint(Operations.READ)
	@PostMapping("/interface/form")
	public FormDescription interfaceForm(@RequestBody FormRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.interfaceForm(body, SystemUtils.getCurUser().getDomainId(), lang);
	}

	@ManagementEndpoint(Operations.READ)
	@PostMapping("/interface-attribute/form")
	public FormDescription interfaceAttributeForm(@RequestBody FormRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.interfaceAttributeForm(body, SystemUtils.getCurUser().getDomainId(), lang);
	}

	@ManagementEndpoint(Operations.READ)
	@PostMapping("/interface-relationship/form")
	public FormDescription interfaceRelationshipForm(@RequestBody FormRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.interfaceRelationshipForm(body, SystemUtils.getCurUser().getDomainId(), lang);
	}

	@ManagementEndpoint(Operations.READ)
	@PostMapping("/interface-action/form")
	public FormDescription interfaceActionForm(@RequestBody FormRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.interfaceActionForm(body, SystemUtils.getCurUser().getDomainId(), lang);
	}

	@ManagementEndpoint(Operations.READ)
	@PostMapping("/interface-implementation/form")
	public FormDescription interfaceImplementationForm(@RequestBody FormRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return interfaceService.interfaceImplementationForm(body, SystemUtils.getCurUser().getDomainId(), lang);
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping("/object-type")
	public ObjectTypeView objectType(@RequestParam String className,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		new OntologyModelReadScope(executionTarget(executionRequest, user)).requireClasses(className);
		return service.objectType(className, user.getDomainId(), lang);
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping("/object-type/deletion-impact")
	public DeletionImpact deletionImpact(@RequestParam String className,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		new OntologyModelReadScope(executionTarget(executionRequest, user)).requireClasses(className);
		return service.deletionImpact(className, user, lang);
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping("/attributes")
	public List<AttributeView> attributes(@RequestParam(required = false) String className,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		var scope = new OntologyModelReadScope(executionTarget(executionRequest, user));
		scope.requireRequestedClass(className);
		var attributes = service.attributes(className, user.getDomainId(), lang);
		return className == null || className.isBlank() ? scope.visibleAttributes(attributes) : attributes;
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping("/relationships")
	public List<RelationshipView> relationships(@RequestParam(required = false) String className,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		var scope = new OntologyModelReadScope(executionTarget(executionRequest, user));
		scope.requireRequestedClass(className);
		return scope.visibleRelationships(service.relationships(className, user.getDomainId(), lang));
	}

	@ManagementEndpoint(Operations.READ)
	@GetMapping("/relationship")
	public RelationshipView relationship(@RequestParam String relationship,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		var scope = new OntologyModelReadScope(executionTarget(executionRequest, user));
		RelationshipView view = service.relationship(relationship, user.getDomainId(), lang);
		scope.requireClasses(view.fromclass(), view.toclass());
		return view;
	}

	/** Field labels for catalogs that list model objects; readers get them under the same permission as the lists. */
	@ManagementEndpoint(Operations.READ)
	@GetMapping("/field-labels")
	public FieldLabels fieldLabels(@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return service.fieldLabels(lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/object-type/create")
	public ResponseEntity<ObjectTypeView> createObjectType(@RequestBody ObjectTypeCreate body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return ResponseEntity.status(201)
				.body(service.createObjectType(body, SystemUtils.getCurUser(), lang));
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/object-type/update")
	public ObjectTypeView updateObjectType(@RequestBody ObjectTypeUpdateRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return service.updateObjectType(body.className(),
				new ObjectTypeUpdate(body.showName(), body.classDesc(), body.owner(), body.synonyms(),
						body.modelTier(), body.coreLocked(), body.capabilityTags(), body.lifecycleNotes(),
						body.designDecisions()), SystemUtils.getCurUser(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/object-type/delete")
	public ClassDeletion deleteObjectType(@RequestBody ObjectTypeDeleteRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return service.deleteObjectType(body.className(), SystemUtils.getCurUser(), lang);
	}

	/**
	 * Explicitly materialize the selected object type's physical table. The ontology edit path
	 * remains metadata-only; the manager page invokes this owner method from its materialize action.
	 */
	public SchemaMaterializationResult materializeObjectType(String className, String lang) {
		User user = SystemUtils.getCurUser();
		return dataService.materializeObjectType(user.getDomainId(), className, user);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/attribute/create")
	public ResponseEntity<AttributeView> createAttribute(@RequestBody AttributeCreateRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return ResponseEntity.status(201).body(service.createAttribute(body.className(),
				new AttributeCreate(body.name(), body.showName(), body.type(), body.attrDesc(), body.enable(),
						body.businessKey(), body.primaryKey(), body.options(), body.owner(), body.synonyms(),
						body.businessValue(), body.exposureRule(), body.retirementCondition(), body.designDecisions()),
				SystemUtils.getCurUser(), lang));
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/attribute/update")
	public AttributeView updateAttribute(@RequestBody AttributeUpdateRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return service.updateAttribute(body.className(), body.name(),
				new AttributeUpdate(body.showName(), body.attrDesc(), body.enable(), body.businessKey(),
						body.primaryKey(), body.options(), body.owner(), body.synonyms(), body.businessValue(),
						body.exposureRule(), body.retirementCondition(), body.designDecisions()),
				SystemUtils.getCurUser(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/attribute/primary-key")
	public List<AttributeView> setPrimaryKey(@RequestBody PrimaryKeyRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return service.setPrimaryKey(body.className(), body.name(), SystemUtils.getCurUser(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/attribute/delete")
	public ResponseEntity<Map<String, Object>> deleteAttribute(@RequestBody AttributeDeleteRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		service.deleteAttribute(body.className(), body.name(), SystemUtils.getCurUser(), lang);
		return ResponseEntity.ok(Map.of());
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/relationship/create")
	public ResponseEntity<RelationshipView> createRelationship(@RequestBody RelationshipCreate body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return ResponseEntity.status(201)
				.body(service.createRelationship(body, SystemUtils.getCurUser(), lang));
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/relationship/update")
	public RelationshipView updateRelationship(@RequestBody RelationshipUpdateRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		return service.updateRelationship(body.relationship(),
				new RelationshipUpdate(body.desc(), body.fromField(), body.toField(), body.owner(), body.synonyms(),
						body.designDecisions()),
				SystemUtils.getCurUser(), lang);
	}

	@ManagementEndpoint(Operations.CHANGE)
	@PostMapping("/relationship/delete")
	public ResponseEntity<Map<String, Object>> deleteRelationship(@RequestBody RelationshipDeleteRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		service.deleteRelationship(body.relationship(), SystemUtils.getCurUser(), lang);
		return ResponseEntity.ok(Map.of());
	}

	@ManagementEndpoint(Operations.READ)
	@PostMapping("/object-type/form")
	public FormDescription objectTypeForm(@RequestBody FormRequest body,
			@RequestParam(value = "mode", required = false) String mode,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		var scope = new OntologyModelReadScope(executionTarget(executionRequest, user));
		scope.requireObjectTypeForm(body);
		if ("inline".equals(mode)) {
			return service.objectTypeInlineForm(body, user.getDomainId(), lang);
		}
		return service.objectTypeForm(body, user.getDomainId(), lang);
	}

	@ManagementEndpoint(Operations.READ)
	@PostMapping("/attribute/form")
	public FormDescription attributeForm(@RequestBody FormRequest body,
			@RequestParam(value = "mode", required = false) String mode,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		var scope = new OntologyModelReadScope(executionTarget(executionRequest, user));
		scope.requireAttributeForm(body);
		if ("inline".equals(mode)) {
			return service.attributeInlineForm(body, user.getDomainId(), lang);
		}
		return service.attributeForm(body, user.getDomainId(), lang);
	}

	@ManagementEndpoint(Operations.READ)
	@PostMapping("/relationship/form")
	public FormDescription relationshipForm(@RequestBody FormRequest body,
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			HttpServletRequest executionRequest) {
		User user = SystemUtils.getCurUser();
		var scope = new OntologyModelReadScope(executionTarget(executionRequest, user));
		scope.requireRelationshipForm(body, id -> service.relationship(id, user.getDomainId(), lang));
		return service.relationshipForm(body, user.getDomainId(), lang);
	}

	private ExecutionTarget executionTarget(HttpServletRequest executionRequest, User user) {
		if (executionRequest == null || executionRequest.getHeader("X-Ontomato-Retrieval-Caller-Id") == null) {
			return ExecutionTarget.LIVE;
		}
		UserDataPermission permission = identityService == null ? null : identityService.getCurrentUserDataPermission();
		return agentExecutionScope.target(executionRequest, user, permission, ExecutionTarget.LIVE);
	}

}
