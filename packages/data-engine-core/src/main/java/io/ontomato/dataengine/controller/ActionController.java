package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;

import java.time.Instant;
import java.time.format.DateTimeFormatter;
import java.time.format.DateTimeFormatterBuilder;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.stream.Collectors;
import java.util.stream.Stream;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseBody;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.server.ResponseStatusException;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.PythonExecuteResult;
import io.ontomato.dataengine.bean.action.Action;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.impl.ABCProgramServiceImpl;
import io.ontomato.dataengine.service.impl.ActionDefinitionProjector;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.config.SSOProps;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.security.CaseExecutionGuard;
import io.ontomato.dataengine.service.ActionCallerCredential;
import io.ontomato.dataengine.service.ActionExecutionFiles;
import io.ontomato.dataengine.service.ActionFileLimits;
import io.ontomato.dataengine.service.ActionMultipartParser;
import io.ontomato.dataengine.service.ActionForm;
import io.ontomato.dataengine.service.ActionPreconditionService.CallerScopeDenied;
import io.ontomato.dataengine.service.ActionService;
import io.ontomato.dataengine.service.ActionTrialService;
import io.ontomato.dataengine.service.ActionTrialStore;
import io.ontomato.dataengine.service.FunctionExplanationStatus;
import io.ontomato.dataengine.service.ActionDerivedPanelPresentation;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.SandboxPermissionPresentation;
import io.ontomato.dataengine.service.sys.impl.MemberSubjectDirectory;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.sys.impl.MemberCapabilityGrantLookup.Admission;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.authorization.ActionAuthorization;
import io.ontomato.dataengine.service.authorization.AuthorizationService.ActionPath;
import io.ontomato.dataengine.service.authorization.AuthorizationService.Standalone;
import io.ontomato.dataengine.service.authorization.AuthorizationService.WorkflowStep;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import org.springframework.context.annotation.Bean;
import org.springframework.context.i18n.LocaleContextHolder;
import java.util.function.BiFunction;
import java.util.function.Predicate;
import java.util.function.Supplier;
import io.ontomato.dataengine.service.ExecutionTarget;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.ExceptionHandler;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.ApiKeyRequest;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.extern.slf4j.Slf4j;

@Slf4j
@RestController
@Owned
public class ActionController {
    private static final DateTimeFormatter PANEL_UPDATED_AT = new DateTimeFormatterBuilder().appendInstant(3).toFormatter();

    private final io.ontomato.dataengine.service.agent.AgentExecutionScope agentExecutionScope;

    public ActionController(io.ontomato.dataengine.service.agent.AgentExecutionScope agentExecutionScope) {
        this.agentExecutionScope = agentExecutionScope;
    }

	@Autowired
    private SaTokenIdentityService identityService;
	
	@Autowired
	private BusinessConfigService businessConfigService;

	@Autowired(required = false)
	private SSOProps ssoProps;
	
	@Autowired
	private ActionService actionService;

    @Autowired private ActionAuthorization authorization;

    @ExceptionHandler(ActionAuthorization.Denied.class)
    public ResponseEntity<Map<String, Object>> forbidden(ActionAuthorization.Denied denied) {
        var refusal = new PlatformRefusalException(HttpStatus.FORBIDDEN, denied.code(), denied.getMessage(), denied.params());
        return ResponseEntity.status(refusal.getStatusCode()).body(BaseControllerAdvice.platformRefusalBody(refusal));
    }

	@Autowired
	private CaseExecutionGuard caseExecutionGuard;

	@Autowired
	private LangService langService;

	@Autowired
	private CoreAssetProductReferences productReferences;

	@Autowired
	private SandboxPermissionPresentation sandboxPermissionPresentation;

	@Autowired private ActionTrialService actionTrials;

	@Autowired private ActionTrialStore actionTrialStore;

	@Autowired(required = false) private FunctionExplanationStatus explanationStatus;

	@Autowired
	private MemberSubjectDirectory subjectDirectory;

	@Autowired
	private ObjectMapper objectMapper;
	
	@ManagementEndpoint(value = ObjectSave.ACTION, enforced = false)
	@PostMapping("/action/generateFromNatureLanguage")
    @ResponseBody
    public JSONObject generateFromNatureLanguage(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
	    	User user = SystemUtils.getCurUser();
			String question = param.getString("question");
			Boolean persistence = param.getBoolean("persistence");
			if (persistence == null) {
				persistence = false;
			}
			JSONObject structuredSpec = param.getJSONObject("structuredSpec");
			Action action = actionService.generateFromNatureLanguage(question, lang, user.getDomainId(), persistence, structuredSpec);
			if (action == null) {
				throw new Exception(langService.get(lang, "Action.notGenerated"));
			}
			ret.put("success", true);
			ret.put("data", action);
		} catch (Exception e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

	/**
	 * The Action a save writes. A request that names its submittedFields changes only those: the saved Action, or a new
	 * one's defaults, with each submitted field taken from the request; a draft's explanation reference travels with it.
	 * Without them, the request is the whole Action.
	 */
	private JSONObject submittedValues(JSONObject param, String domainId, String lang) throws Exception {
		List<String> submitted = param.getList("submittedFields", String.class);
		param.remove("submittedFields");
		if (submitted == null) return param;
		String id = param.getString("id");
		JSONObject saved;
		if (id == null) {
			saved = ActionForm.defaultValues();
		} else {
			Action stored = actionService.queryById(id);
			if (stored == null || !domainId.equals(stored.getDomainId()))
				throw new OwnerRefusal("ACTION_NOT_FOUND", langService.get(lang, "Action.notFound"));
			saved = PanelFormFields.asset(stored);
		}
		JSONObject values = PanelFormFields.withSubmitted(saved, param, submitted);
		if (id != null) values.put("id", id);
		if (param.containsKey("explanationRef")) values.put("explanationRef", param.get("explanationRef"));
		return values;
	}

	@ManagementEndpoint(value = ObjectSave.ACTION, enforced = false)
	@PostMapping("/action/save")
    @ResponseBody
    public JSONObject save(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject request) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			String requestedStatus = request.getString("status");
			ActionForm.requireDraftStatus(requestedStatus);
			JSONObject param = submittedValues(request, user.getDomainId(), lang);
			Function acceptedFunction;
			try {
				acceptedFunction = Function.fromAsset(param);
			} catch (IllegalArgumentException e) {
				throw new OwnerFieldRefusal("ACTION_FUNCTION_INVALID", "/function", "invalid_object", e.getMessage());
			}
            Action action = param.to(Action.class);
            if (param.get("coauthorIds") != null && (!(param.get("coauthorIds") instanceof List<?> authors)
                    || authors.stream().anyMatch(author -> !(author instanceof String id) || id.isBlank())))
                throw new OwnerFieldRefusal("ACTION_COAUTHORS_INVALID", "/coauthorIds", "invalid_option",
                        "Expected an array of nonempty user IDs.");
            action.setFunction(acceptedFunction);
            action.setStatus(requestedStatus);
			action.setDomainId(user.getDomainId());
			action.setCreatedBy(user.getId());
			Action saved = actionService.save(action, param.getString("explanationRef"),
					new io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner(user.getId(), user.getDomainId()), lang);
			ret.put("data", withDisplay(saved, subjectNames(user.getDomainId(), List.of(saved)), lang));
			ret.put("success", true);
		} catch (OwnerRefusal e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			e.writeTo(ret);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

	@PostMapping("/action/delete")
    @ResponseBody
    public JSONObject delete(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			String id = param.getString("id");
			actionService.delete(id, lang, SystemUtils.getCurUser());
			ret.put("success", true);
		} catch (OwnerRefusal e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			e.writeTo(ret);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@PostMapping("/action/queryById")
    @ResponseBody
    public JSONObject queryById(@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, defaultValue = "en") String lang,
		@RequestBody JSONObject param, jakarta.servlet.http.HttpServletRequest request) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			String id = param.getString("id");
			Action action = ownedAction(id, user.getDomainId());
			ret.put("success", true);
			if (action == null) {
				ret.put("data", null);
			} else {
				if ("execute".equals(param.getString("purpose"))) {
                    admitExecutionDefinition(action, lang, () -> authorization.subject(user), ExecutionTarget.LIVE);
                    return JSONObject.of("success", true, "data", executionDefinition(action));
                }
                var subject = authorization.subject(user);
                boolean publicationReview = "publication-review".equals(param.getString("purpose"));
                ObjectNode display = readDefinition(action, user.getDomainId(), lang, subject, publicationReview);
				if (publicationReview) addPublicationReview(display, action, lang);
				ret.put("data", display);
			}
		} catch (OwnerRefusal e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			e.writeTo(ret);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
	@Bean
	WorkbenchPanelRead actionPanelCount() {
		return new WorkbenchPanelRead("platform:Action", "count", (subject, parameters) ->
				Map.of("rows", List.of(), "total", actionService.count(null, null, null,
						subject.identity().domainId(), visibleActions(subject, false))));
	}

	private record ActionInstance(String id, String name, String status) {}
	private record ActionProvenance(String name, String createdBy, String reviewedBy) {}

	@Bean
	WorkbenchPanelRead actionInstanceDirectory() {
		return new WorkbenchPanelRead("platform:Action", "instanceDirectory", (subject, parameters) ->
				actionService.listVisibleDefinitions(subject, null, null).stream()
						.map(action -> new ActionInstance(action.getId(), action.getName(), action.getStatus())).toList());
	}

	@Bean
	WorkbenchPanelRead actionInstanceProvenance() {
		return new WorkbenchPanelRead("platform:Action", "instanceProvenance", (subject, parameters) ->
				actionService.listVisibleDefinitions(subject, null, null).stream()
						.map(action -> new ActionProvenance(
								StringUtils.hasText(action.getName()) ? action.getName() : action.getId(),
								action.getCreatedBy(), action.getReviewedBy())).toList());
	}

	@Bean
	WorkbenchPanelRead actionPanelList() {
		return new WorkbenchPanelRead("platform:Action", "list", (subject, parameters) -> {
			String lang = LocaleContextHolder.getLocale().toLanguageTag();
			var actions = readDefinitions(subject, null, null, lang);
			var labels = actionRecordLabels(lang);
			ArrayNode records = objectMapper.createArrayNode();
			for (JsonNode action : actions) records.add(actionRecord(action, labels));
			return records;
		});
	}

	@Bean
	WorkbenchPanelRead actionPanelExecutionCatalog() {
		return new WorkbenchPanelRead("platform:Action", "executionCatalog", (subject, parameters) -> {
			if (!(parameters.get("ids") instanceof List<?> ids) || ids.isEmpty()
					|| ids.stream().anyMatch(id -> !(id instanceof String key) || key.isBlank()))
				throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected nonempty Action IDs");
			var candidates = actionService.queryPublishedByIds(subject.identity().domainId(),
					ids.stream().map(String.class::cast).toList());
			return executionCatalog(subject, candidates);
		});
	}

	@Bean
	WorkbenchPanelRead actionPanelSandboxCapability() {
		return new WorkbenchPanelRead("platform:Action", "sandboxCapability", (subject, parameters) -> {
			String lang = LocaleContextHolder.getLocale().toLanguageTag();
			var capability = sandboxPermissions.read(subject.identity().domainId());
			var sandbox = sandboxPermissionPresentation.present(capability, lang);
			return JSONObject.of("primaryKey", "domain",
					"label", langService.get(lang, "panels.dataAdapters.sandbox.title"),
					"fields", JSONObject.of("sandboxStatus", sandbox.status(), "sandboxDetail", sandbox.detail()),
					"fieldLabels", JSONObject.of(
							"sandboxStatus", langService.get(lang, "panels.dataAdapters.sandbox.status"),
							"sandboxDetail", langService.get(lang, "panels.dataAdapters.sandbox.detail")),
					"tones", JSONObject.of("sandboxStatus", sandbox.tone()),
					"outputs", JSONObject.of("sandboxStatus", capability.getString("status"),
							"sandboxSupported", capability.getBoolean("supported"),
							"sandboxCanCreateAndDrop", capability.getBoolean("canCreateAndDrop"),
							"sandboxReason", capability.getString("reason"),
							"sandboxProbeNote", capability.getString("probeNote")));
		});
	}

	@Bean
	WorkbenchPanelRead actionPanelRecord() {
		return actionDefinitionPanelRead("record", (action, lang) -> actionRecord(action, actionRecordLabels(lang)));
	}

	public String productGraphLabel(SubjectContext subject, String id) {
		Action action = ownedAction(id, subject.identity().domainId());
		return action != null && authorization.allowsDefinition(subject, action) ? action.getName() : null;
	}

	@Bean
	WorkbenchPanelRead actionPanelTrialSummary() {
		return actionDefinitionPanelRead("trialSummary", this::actionTrialSummary);
	}

	@Bean
	WorkbenchPanelRead actionPanelTrialInput() {
		return new WorkbenchPanelRead("platform:Action", "trialInput", (subject, parameters) -> {
			Action action = actionForTrialInput(subject, (String) parameters.get("primaryKey"));
			if (action == null) return null;
			List<JSONObject> paramDefs = trialParameters(action).stream()
							.map(parameter -> JSONObject.of("name", parameter.getName(), "type", parameter.getType(),
									"description", parameter.getDescription()))
							.toList();
			ActionFileLimits limits = ActionFileLimits.current();
			return JSONObject.of("parameters", paramDefs, "maxFileBytes", limits.maxFileBytes(),
					"maxTotalFileBytes", limits.maxTotalBytes());
		});
	}

	private Action actionForTrialInput(SubjectContext subject, String id) {
		Action action = ownedAction(id, subject.identity().domainId());
		if (action != null) authorization.requireDefinition(subject, action);
		return action;
	}

	private static List<Parameter> trialParameters(Action action) {
		Function function = action.getFunction();
		return function == null || function.getParameters() == null ? List.of() : function.getParameters();
	}

	@Bean
	WorkbenchPanelRead actionPanelTrialInputDescription() {
		return new WorkbenchPanelRead(ActionPanelOperations.TYPE, ActionPanelOperations.TRIAL_INPUT, (subject, parameters) -> {
			Action action = actionForTrialInput(subject, (String) parameters.get("primaryKey"));
			if (action == null) return null;
			ActionFileLimits limits = ActionFileLimits.current();
			return ActionPanelOperations.trialInputDescription(trialParameters(action), limits.maxFileBytes(),
					limits.maxTotalBytes(), LocaleContextHolder.getLocale().toLanguageTag());
		});
	}

	@Bean
	WorkbenchPanelRead actionPanelDefinition() {
		return actionDefinitionPanelRead("definition", (action, lang) -> action.get("definition"));
	}

	@Bean
	WorkbenchPanelRead actionPanelExplanation() {
		return actionDefinitionPanelRead("explanation", (action, lang) -> actionExplanation(action));
	}

	@Bean
	WorkbenchPanelRead actionPanelDerivedSummary() {
		return actionDerivedPanelRead("derivedSummary", ActionDerivedPanelPresentation::derivedSummary);
	}

	@Bean
	WorkbenchPanelRead actionPanelDerivedEffects() {
		return actionDerivedPanelRead("derivedEffects", ActionDerivedPanelPresentation::derivedEffects);
	}

	@Bean
	WorkbenchPanelRead actionPanelDerivedParameters() {
		return actionDerivedPanelRead("derivedParameters", ActionDerivedPanelPresentation::derivedParameters);
	}

	@Bean
	WorkbenchPanelRead actionPanelDerivedConditions() {
		return actionDerivedPanelRead("derivedConditions", ActionDerivedPanelPresentation::derivedConditions);
	}

	@Bean
	WorkbenchPanelRead actionPanelAnnotatedExplanation() {
		return actionDerivedPanelRead("annotatedExplanation", ActionDerivedPanelPresentation::annotatedExplanation);
	}

	@Bean
	WorkbenchPanelRead actionPanelForm() {
		return WorkbenchPanelRead.form("platform:Action", false, actionService::definitionForm);
	}

	@Bean
	WorkbenchPanelRead actionPanelStatusInputDescription() {
		var statusForm = WorkbenchPanelRead.form("platform:Action", true, actionService::definitionForm).handler();
		return new WorkbenchPanelRead(ActionPanelOperations.TYPE, ActionPanelOperations.STATUS_INPUT, (subject, parameters) ->
				ActionPanelOperations.statusInputDescription((JSONObject) statusForm.read(subject, parameters)));
	}

	@Bean
	WorkbenchPanelRead actionPanelDeleteRefusal() {
		return new WorkbenchPanelRead("platform:Action", "deleteRefusal", (subject, parameters) -> {
			var keys = WorkbenchPanelRead.availabilityPrimaryKeys(parameters);
			String lang = LocaleContextHolder.getLocale().toLanguageTag();
			var reasons = new ArrayList<String>(keys.size());
			for (String key : keys) {
				try {
					reasons.add(actionService.deleteRefusal(key, lang, subject));
				} catch (OwnerRefusal refusal) {
					if ("ACTION_NOT_FOUND".equals(refusal.code())) reasons.add(refusal.getMessage());
					else throw refusal;
				}
			}
			return reasons;
		});
	}

	@Bean
	WorkbenchPanelRead actionPanelExecutionDefinitions() {
		return WorkbenchPanelRead.callerScopedMetadata("platform:Action", "executionDefinitions",
				(subject, parameters, scope) -> {
					if (!(parameters.get("actions") instanceof List<?> actions))
						throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected action descriptions");
					var results = new ArrayList<JSONObject>(actions.size());
					for (Object item : actions) {
						if (!(item instanceof Map<?, ?> description))
							throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected an action description");
						results.add(panelExecutionDescription(subject, description, scope));
					}
					return results;
				});
	}

	private JSONObject panelExecutionDescription(SubjectContext subject, Map<?, ?> description, ExecutionTarget scope) {
		try {
			return panelExecutionDefinition(subject, description, scope);
		} catch (ActionAuthorization.Denied refusal) {
			return JSONObject.of("status", "forbidden", "code", refusal.code(), "error", refusal.getMessage());
		} catch (OwnerRefusal refusal) {
			return JSONObject.of("status", "error", "code", refusal.code(), "error", refusal.getMessage());
		} catch (ResponseStatusException refusal) {
			if (refusal.getStatusCode().value() != 403) throw refusal;
			return JSONObject.of("status", "forbidden", "error", refusal.getReason());
		}
	}

	private JSONObject panelExecutionDefinition(SubjectContext subject, Map<?, ?> parameters, ExecutionTarget scope) {
		if (!(parameters.get("primaryKey") instanceof String id) || id.isBlank())
			throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected an action id");
		String lang = LocaleContextHolder.getLocale().toLanguageTag();
		Action action = ownedAction(id, subject.identity().domainId());
		if (action == null) throw new OwnerRefusal("ACTION_NOT_FOUND", "The action does not exist");
		var admission = admitExecutionDefinition(action, lang, () -> subject, scope);
		var object = parameters.get("object");
		var target = action.getTarget();
		var bound = new JSONObject();
		var readOnly = List.<String>of();
		if (target == null) {
			if (object != null)
				throw new OwnerRefusal("ACTION_NOT_OBJECT_ACTION", "This action does not act on an object");
		} else {
			if (object == null)
				throw new OwnerRefusal("ACTION_TARGET_REQUIRED", "This action requires a target object");
			if (!(object instanceof Map<?, ?> selected) || !(selected.get("className") instanceof String className)
					|| className.isBlank() || !(selected.get("primaryKey") instanceof String key) || key.isBlank())
				throw new OwnerRefusal("ACTION_TARGET_INVALID", "Expected an object class name and primary key");
			if (!target.className().equals(className))
				throw new OwnerRefusal("ACTION_TARGET_MISMATCH", "This action acts on another object type");
			bound.put(target.keyParameter(), key);
			readOnly = List.of(target.keyParameter());
		}
		try {
			actionService.requireExecutionForm(action, bound, readOnly, lang, subject, admission, scope);
		} catch (CallerScopeDenied refusal) {
			// The definition and binding were admitted. Only send the fields used to render the disabled button.
			var parametersForDisplay = action.getFunction().getParameters().stream()
					.map(parameter -> JSONObject.of("name", parameter.getName(), "type", parameter.getType(),
							"description", parameter.getDescription())).toList();
			var payload = JSONObject.of("id", action.getId(), "name", action.getName(), "target", target,
					"function", JSONObject.of("parameters", parametersForDisplay));
			if (Parameter.hasFileParameter(action.getFunction().getParameters())) {
				ActionFileLimits limits = ActionFileLimits.current();
				payload.put("maxFileBytes", limits.maxFileBytes());
				payload.put("maxTotalFileBytes", limits.maxTotalBytes());
			}
			return JSONObject.of("status", "forbidden", "code", refusal.code(), "error", refusal.getMessage(), "payload", payload);
		}
		var definition = executionDefinition(action);
		return JSONObject.of("status", "ready", "payload", definition);
	}

	private Admission admitExecutionDefinition(Action action, String lang, Supplier<SubjectContext> subject, ExecutionTarget target) {
		if (!target.testing() && !Action.STATUS_PUBLISHED.equals(action.getStatus()))
			throw new OwnerRefusal("ACTION_NOT_EXECUTABLE", langService.get(lang, "Action.notPublished"));
		return authorization.requireExecution(subject.get(), action, new Standalone(), target);
	}

	private WorkbenchPanelRead actionDerivedPanelRead(String name,
			java.util.function.Function<ActionDerivedPanelPresentation, JsonNode> present) {
		return actionDefinitionPanelRead(name, (action, lang) ->
				present.apply(new ActionDerivedPanelPresentation(action, key -> langService.get(lang, key))));
	}

	private WorkbenchPanelRead actionDefinitionPanelRead(String name, BiFunction<ObjectNode, String, JsonNode> present) {
		return new WorkbenchPanelRead("platform:Action", name, (subject, parameters) -> {
			String domain = subject.identity().domainId();
			Action action = ownedAction((String) parameters.get("primaryKey"), domain);
			if (action == null) return null;
			String lang = LocaleContextHolder.getLocale().toLanguageTag();
			return present.apply(readDefinition(action, domain, lang, subject, false), lang);
		});
	}

	private ObjectNode actionRecordLabels(String lang) {
		var labels = objectMapper.createObjectNode();
		for (String field : List.of("status", "origin", "createdBy", "reviewedBy", "function", "updatedAt"))
			labels.put(field, langService.get(lang, "panels.action.fields." + field));
		return labels;
	}

	private ObjectNode actionRecord(JsonNode action, ObjectNode labels) {
		var record = actionRecordIdentity(action);
		// Match the panel's JavaScript trim semantics for stored descriptions.
		String description = action.path("description").asText("").replaceAll(
				"^[\\s\\p{Z}\\uFEFF]+|[\\s\\p{Z}\\uFEFF]+\\z", "");
		if (!description.isEmpty()) record.put("subtitle", description);
		record.set("fieldLabels", labels);
		var fields = record.putObject("fields");
		fields.put("status", action.path("statusLabel").asText(""));
		fields.put("origin", action.path("originLabel").asText(""));
		fields.put("createdBy", action.path("createdByName").asText(""));
		fields.put("reviewedBy", action.path("reviewedByName").asText(""));
		fields.put("function", action.path("function").path("name").asText(""));
		fields.put("updatedAt", action.hasNonNull("modifyTimestamp")
				? PANEL_UPDATED_AT.format(Instant.ofEpochMilli(action.get("modifyTimestamp").longValue())) : "");
		String tone = switch (action.path("status").asText("")) {
			case Action.STATUS_PUBLISHED -> "success";
			case Action.STATUS_PENDING_REVIEW -> "warning";
			case Action.STATUS_UNUSED -> "info";
			default -> null;
		};
		if (tone != null) record.putObject("tones").put("status", tone);
		record.set("outputs", actionTrialOutputs(action));
		return record;
	}

	private ObjectNode actionRecordIdentity(JsonNode action) {
		var record = objectMapper.createObjectNode();
		record.set("primaryKey", action.get("id"));
		record.set("label", action.get("name"));
		return record;
	}

	private ObjectNode actionTrialOutputs(JsonNode action) {
		var outputs = objectMapper.createObjectNode();
		outputs.set("actionStatus", action.get("status"));
		for (String key : List.of("trialStatus", "trialStatusLabel", "lastTrialAt", "lastTrialError",
				"publishBlockedCode", "publishBlockedReason", "explanationStatus", "explanationError",
				"writeScopeDrift", "writeScopeDriftDetail"))
			outputs.set(key, action.get(key));
		return outputs;
	}

	private ObjectNode actionTrialSummary(ObjectNode action, String lang) {
		var record = actionRecordIdentity(action);
		var labels = record.putObject("fieldLabels");
		labels.put("writeScope", langService.get(lang, "panels.action.trial.fields.writeScope"));
		labels.put("trialStatus", langService.get(lang, "panels.action.trial.fields.status"));
		labels.put("lastTrialAt", langService.get(lang, "panels.action.trial.fields.testedAt"));
		labels.put("trialDetail", langService.get(lang, "panels.action.trial.fields.detail"));
		labels.put("trialOutput", langService.get(lang, "panels.action.trial.fields.output"));
		labels.put("trialTechnicalDetail", langService.get(lang, "panels.action.trial.fields.technicalDetail"));
		var outputs = actionTrialOutputs(action);
		var fields = record.putObject("fields");
		JsonNode effectiveWriteClasses = action.path("effectiveWriteClasses");
		boolean published = Action.STATUS_PUBLISHED.equals(outputs.path("actionStatus").asText());
		boolean writeScopeKnown = published
				? !action.path("frozenWriteClasses").isMissingNode() && !action.path("frozenWriteClasses").isNull()
				: "ready".equals(outputs.path("explanationStatus").asText());
		if (effectiveWriteClasses.isArray() && !effectiveWriteClasses.isEmpty()) {
			record.putObject("tags").set("writeScope", effectiveWriteClasses);
		} else if (writeScopeKnown) {
			fields.put("writeScope", langService.get(lang, "panels.action.trial.writeScopeNone"));
		} else {
			fields.put("writeScope", langService.get(lang, "panels.action.trial.writeScopePending"));
		}
		fields.set("trialStatus", outputs.get("trialStatusLabel"));
		fields.put("lastTrialAt", outputs.get("lastTrialAt").asText("—"));
		String trialStatus = outputs.get("trialStatus").asText();
		String detail = null;
		if ("failed".equals(trialStatus)) {
			String rawError = outputs.get("lastTrialError").asText(null);
			String errorCode = action.path("lastTrialErrorCode").asText(null);
			String errorDetail = action.path("lastTrialErrorDetail").asText(null);
			detail = humanTrialFailureSummary(rawError, errorCode, lang);
			String technical = StringUtils.hasText(errorDetail) ? errorDetail : rawError;
			if (StringUtils.hasText(technical)) {
				fields.set("trialTechnicalDetail", collapsibleDetailField(
						langService.get(lang, "panels.action.trial.technicalDetailToggle"), technical));
			}
		} else if ("passed".equals(trialStatus)) {
			String rawResult = action.path("lastTrialResult").asText(null);
			if (StringUtils.hasText(rawResult)) {
				applyTrialOutputFields(fields, rawResult, lang);
			}
		}
		if (detail == null) detail = outputs.get("publishBlockedReason").asText(null);
		if (detail == null) {
			detail = Action.STATUS_PUBLISHED.equals(outputs.get("actionStatus").asText())
					? langService.get(lang, "panels.action.trial.alreadyPublished")
					: trialStatus.equals("passed") && outputs.get("publishBlockedCode").isNull()
							? langService.get(lang, "panels.action.trial.readyToPublish") : "";
		}
		fields.put("trialDetail", detail);
		record.putObject("tones").put("trialStatus", switch (trialStatus) {
			case "passed" -> "success";
			case "failed" -> "danger";
			default -> "warning";
		});
		record.set("outputs", outputs);
		return record;
	}

	private String humanTrialFailureSummary(String rawError, String errorCode, String lang) {
		if (ActionTrialService.CODE_MISSING_SAMPLE_DATA.equals(errorCode) && StringUtils.hasText(rawError)) {
			return rawError;
		}
		if (StringUtils.hasText(rawError)) {
			String preconditionPrefix = langService.get(lang, "Action.preconditionFailed");
			String targetOutsideScope = langService.get(lang, "Action.targetOutsideScope");
			if ((StringUtils.hasText(preconditionPrefix) && rawError.startsWith(preconditionPrefix))
					|| (StringUtils.hasText(targetOutsideScope) && rawError.equals(targetOutsideScope))) {
				return rawError;
			}
		}
		return langService.get(lang, "panels.action.trial.executionFailed");
	}

	private void applyTrialOutputFields(ObjectNode fields, String rawResult, String lang) {
		String trimmed = rawResult.trim();
		String technical = trimmed;
		try {
			JsonNode parsed = objectMapper.readTree(trimmed);
			technical = objectMapper.writerWithDefaultPrettyPrinter().writeValueAsString(parsed);
			if (parsed.isObject() && parsed.size() == 1 && parsed.has("completed") && parsed.get("completed").isBoolean()
					&& parsed.get("completed").booleanValue()) {
				fields.put("trialOutput", langService.get(lang, "panels.action.trial.completedNoOutput"));
			} else if (parsed.isObject() && parsed.size() == 1 && parsed.has("answer")) {
				JsonNode answer = parsed.get("answer");
				if (answer.isNull()) {
					fields.put("trialOutput", langService.get(lang, "panels.action.trial.completedNoOutput"));
				} else if (answer.isObject() && !answer.isEmpty()) {
					fields.set("trialOutput", jsonValueField(answer));
				} else if (answer.isArray()) {
					fields.put("trialOutput", formatCount(lang, "panels.action.trial.outputRowCount", answer.size()));
				} else {
					fields.put("trialOutput", answer.asText());
				}
			} else if (parsed.isObject() && !parsed.isEmpty()) {
				fields.set("trialOutput", jsonValueField(parsed));
			} else if (parsed.isArray()) {
				fields.put("trialOutput", formatCount(lang, "panels.action.trial.outputRowCount", parsed.size()));
			} else {
				fields.put("trialOutput", parsed.asText());
			}
		} catch (Exception ignored) {
			fields.put("trialOutput", trimmed);
		}
		fields.set("trialTechnicalDetail", collapsibleDetailField(
				langService.get(lang, "panels.action.trial.technicalDetailToggle"), technical));
	}

	private ObjectNode jsonValueField(JsonNode value) {
		var field = objectMapper.createObjectNode();
		field.put("kind", "json");
		field.set("value", value);
		return field;
	}

	private ObjectNode collapsibleDetailField(String summary, String content) {
		var field = objectMapper.createObjectNode();
		field.put("kind", "details");
		field.put("summary", summary);
		field.put("content", content);
		field.put("monospace", true);
		return field;
	}

	private String formatCount(String lang, String key, int count) {
		String template = langService.get(lang, key);
		if (template != null && template.contains("{0}")) return template.replace("{0}", String.valueOf(count));
		return (template == null || template.isBlank() ? key : template) + ": " + count;
	}

	private ObjectNode actionExplanation(ObjectNode action) {
		var explanation = objectMapper.createObjectNode();
		var function = action.path("function");
		var files = function.path("files");
		if (files.isArray() && !files.isEmpty()) {
			explanation.set("files", files);
			if (files.size() == 1 && files.get(0).hasNonNull("content")) {
				explanation.set("code", files.get(0).get("content"));
			}
		}
		for (String key : List.of("codeHash", "explanationVersion", "businessMeaning"))
			if (action.hasNonNull(key)) explanation.set(key, action.get(key));
		if (action.hasNonNull("codeSegments")) explanation.set("codeSegments", action.get("codeSegments"));
		else explanation.putArray("codeSegments");
		return explanation;
	}

	private Action ownedAction(String id, String domain) {
		Action action = actionService.queryById(id);
		return action != null && domain.equals(action.getDomainId()) ? action : null;
	}

	private ObjectNode readDefinition(Action action, String domain, String lang, SubjectContext subject,
			boolean publicationReview) {
		if (publicationReview) authorization.requireEdit(subject, action);
		else authorization.requireDefinition(subject, action);
		return withDisplay(action, subjectNames(domain, List.of(action)), lang);
	}

	private void addPublicationReview(ObjectNode display, Action action, String lang) {
		display.set("sandboxTrialLabel", display.get("trialStatusLabel"));
		if (!FunctionPackage.isExplanationReady(action.getFunction()))
			display.put("explanationMissingLabel", langService.get(lang, "Action.explanationMissing"));
		String writeScopeSummary = writeScopeSummaryLabel(action, lang);
		if (writeScopeSummary != null) display.put("writeScopeSummaryLabel", writeScopeSummary);
	}

	@PostMapping(ActionPanelOperations.DELETE_IMPACT_PATH)
	public JSONObject inspectPanelDelete(@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, defaultValue = "en") String lang,
			@RequestBody CoreAssetDeleteImpact.Selection request) {
		var ids = request.ids(ActionPanelOperations.TYPE);
		var user = SystemUtils.getCurUser();
		var subject = authorization.subject(user);
		var objects = new ArrayList<JSONObject>();
		for (String id : ids) {
			Action action = ownedAction(id, subject.identity().domainId());
			if (action == null) return JSONObject.of("success", false,
					"code", "ACTION_NOT_FOUND", "message", langService.get(lang, "Action.notFound"));
			authorization.requireEdit(subject, action);
			objects.add(CoreAssetDeleteImpact.object(ActionPanelOperations.TYPE, id, action.getName()));
		}
		var references = productReferences.find(subject, Asset.ACTION, ids);
		var impact = references.present()
				? CoreAssetDeleteImpact.referenced(ActionPanelOperations.deleteImpactText(lang, true),
						objects, references, productReferences, lang)
				: CoreAssetDeleteImpact.impact(ActionPanelOperations.deleteImpactText(lang, false), objects);
		return JSONObject.of("success", true, "data", impact);
	}

	@PostMapping(ActionPanelOperations.PUBLISH_IMPACT)
	public JSONObject inspectActionPublication(@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, defaultValue = "en") String lang,
			@RequestBody JSONObject request) {
		var calls = request.getJSONArray("calls");
		if (calls == null || calls.isEmpty())
			throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected action operations");
		var user = SystemUtils.getCurUser();
		var objects = new JSONArray();
		for (int i = 0; i < calls.size(); i++) {
			var call = calls.getJSONObject(i);
			var input = call.getJSONObject("input");
			var target = call.getJSONObject("target");
			if (input == null || target == null || !ActionPanelOperations.TYPE.equals(target.get("objectType"))
					|| !(target.get("primaryKey") instanceof String id) || id.isBlank())
				throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected action targets and status inputs");
			if (!Action.STATUS_PUBLISHED.equals(input.getString("status"))) continue;
			Action action = ownedAction(id, user.getDomainId());
			if (action == null) return JSONObject.of("success", false,
					"code", "ACTION_NOT_FOUND", "message", langService.get(lang, "Action.notFound"));
			ObjectNode display = readDefinition(action, user.getDomainId(), lang, authorization.subject(user), true);
			addPublicationReview(display, action, lang);
			String label = Stream.of("name", "writeScopeSummaryLabel", "sandboxTrialLabel", "explanationMissingLabel")
					.map(field -> display.path(field).asText(""))
					.filter(text -> !text.isEmpty()).collect(Collectors.joining(" · "));
			objects.add(JSONObject.of("target", JSONObject.of("objectType", ActionPanelOperations.TYPE, "primaryKey", id), "label", label));
		}
		return JSONObject.of("success", true, "data", objects.isEmpty() ? null
				: JSONObject.of("summary", ActionPanelOperations.publishImpactText(lang), "objects", objects, "total", objects.size()));
	}

	private ArrayNode readDefinitions(SubjectContext subject, String status, String className, String lang) {
		return withDisplay(actionService.listVisibleDefinitions(subject, status, className), subject.identity().domainId(), lang);
	}

	private Predicate<Action> visibleActions(SubjectContext subject, boolean execution) {
		return execution ? action -> authorization.standalone(subject, action, ExecutionTarget.LIVE).admitted()
				: action -> authorization.allowsDefinition(subject, action);
	}

	private List<JSONObject> executionCatalog(SubjectContext subject, List<Action> candidates) {
		return candidates.stream().filter(visibleActions(subject, true)).map(ActionController::executionDefinition).toList();
	}
	@PostMapping("/action/queryList")
    @ResponseBody
    public JSONObject queryList(@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, defaultValue = "en") String lang,
		@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			String status = param.getString("status");
			String className = param.getString("className");
            var subject = authorization.subject(user);
            boolean execution = "execute".equals(param.getString("purpose"));
            String selectedStatus = execution ? Action.STATUS_PUBLISHED : status;
            ret.put("success", true);
            if (param.getBooleanValue("countOnly")) {
                ret.put("data", JSONObject.of("total", actionService.count(selectedStatus, null, className, user.getDomainId(),
                        visibleActions(subject, execution))));
            } else if (execution) {
                ret.put("data", executionCatalog(subject, actionService.queryList(selectedStatus, null, className, user.getDomainId())));
            } else {
                ret.put("data", readDefinitions(subject, status, className, lang));
            }
		} catch (Exception e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

    static JSONObject executionDefinition(Action action) {
        var function = action.getFunction();
        boolean hasFileParam = function != null && Parameter.hasFileParameter(function.getParameters());
        JSONObject def = JSONObject.of("id", action.getId(), "name", action.getName(), "target", action.getTarget(),
                "status", action.getStatus(), "description", action.getDescription(),
                "codeHash", action.getCodeHash(), "approvalMode", action.getApprovalMode(),
                "agentAvailable", true,
                "definition", JSONObject.of("affects", executionAffects(action)),
                "function", function == null ? null : JSONObject.of("parameters", function.getParameters()));
        if (hasFileParam) {
            ActionFileLimits limits = ActionFileLimits.current();
            def.put("maxFileBytes", limits.maxFileBytes());
            def.put("maxTotalFileBytes", limits.maxTotalBytes());
        }
        return def;
    }

	@org.springframework.beans.factory.annotation.Autowired
	private io.ontomato.dataengine.service.SandboxPermissionService sandboxPermissions;
	@GetMapping("/action/sandboxCapability")
	public JSONObject sandboxCapability() {
		User user = SystemUtils.getCurUser();
		return JSONObject.of("success", true, "data", sandboxPermissions.read(user.getDomainId()));
	}
	@PostMapping("/action/definitionForm")
	@ResponseBody
	public JSONObject definitionForm(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			var subject = authorization.subject(SystemUtils.getCurUser());
			ret.put("data", actionService.definitionForm(param, lang, subject));
			ret.put("success", true);
		} catch (Exception e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

	@PostMapping("/action/setStatus")
	@ResponseBody
	public JSONObject setStatus(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			List<ActionService.StatusResult> results = actionService.setStatus(user.getDomainId(), user.getId(),
                    statusIds(param), param.getString("status"), lang);
            if (results.stream().allMatch(result -> result.refusal() instanceof ActionAuthorization.Denied))
                throw (ActionAuthorization.Denied) results.getFirst().refusal();
			JSONArray items = new JSONArray();
			for (ActionService.StatusResult result : results) {
				if (result.data() != null) {
					items.add(JSONObject.of("id", result.id(), "outcome", "success", "data", result.data()));
				} else if (result.refusal() != null) {
					items.add(result.refusal().item(result.id()));
				} else {
					items.add(JSONObject.of("id", result.id(), "outcome", "failure",
							"error", JSONObject.of("message", result.error())));
				}
			}
			ret.put("data", JSONObject.of("items", items));
			ret.put("success", true);
		} catch (OwnerRefusal e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			e.writeTo(ret);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

	/** The ids a batch publication-status change acts on; Jackson binds the request array as a List. */
	private static List<String> statusIds(JSONObject param) {
		Object raw = param.get("ids");
		if (!(raw instanceof List<?> list) || list.isEmpty())
			throw new OwnerRefusal("ACTION_STATUS_INVALID", "ids: expected at least one action id");
		List<String> ids = new ArrayList<>();
		for (Object id : list) {
			if (!(id instanceof String text) || text.isBlank())
				throw new OwnerRefusal("ACTION_STATUS_INVALID", "ids: expected action ids");
			ids.add(text);
		}
		return ids;
	}

	@PostMapping("/action/re-explain")
	@ResponseBody
	public JSONObject reExplainActions(@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			@RequestBody(required = false) JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			List<String> ids = new ArrayList<String>();
			JSONArray array = param == null ? null : param.getJSONArray("ids");
			if (array != null) {
				for (int i = 0; i < array.size(); i++) {
					ids.add(array.getString(i));
				}
			}
			Boolean missingOnly = param == null ? null : param.getBoolean("missingOnly");
			ret.put("success", true);
			ret.put("data", actionService.reExplainActions(ids, missingOnly == null || missingOnly, lang));
		} catch (Exception e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@GetMapping("/action/export")
	public ResponseEntity<byte[]> exportActions(@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang) {
		try {
			byte[] data = actionService.exportActions(lang);
			return ResponseEntity.ok()
					.header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"actions.zip\"")
					.contentType(MediaType.APPLICATION_OCTET_STREAM)
					.body(data);
		} catch (Exception e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			log.error(e.getMessage(), e);
			return ResponseEntity.internalServerError().build();
		}
	}

    @Autowired
    private io.ontomato.dataengine.service.sys.impl.LoginTicketStore exportGrants;
    @Autowired
    private io.ontomato.dataengine.config.SSOProps exportLinkSettings;

    @PostMapping("/action/exportLink")
    public ResponseEntity<Map<String, Object>> issueExportLink(jakarta.servlet.http.HttpServletRequest request) {
        io.ontomato.dataengine.controller.sys.CredentialDelivery.requireInteractiveLogin(request);
        if (SystemUtils.getCurUser() == null) {
            throw new org.springframework.web.server.ResponseStatusException(HttpStatus.UNAUTHORIZED);
        }
        String token = cn.dev33.satoken.stp.StpUtil.getTokenValue();
        String grant = exportGrants.issue("action-export", "", token, java.time.Duration.ofSeconds(60));
        return ResponseEntity.ok().cacheControl(org.springframework.http.CacheControl.noStore())
                .body(Map.of("path", exportLinkSettings.getPublicBasePath() +
                        "/api/data-query/action/exportDownload?grant=" + grant, "expiresInSeconds", 60));
    }

    @GetMapping("/action/exportDownload")
    public ResponseEntity<byte[]> redeemExportLink(jakarta.servlet.http.HttpServletRequest request,
            @RequestParam String grant) throws Exception {
        if (!"GET".equals(request.getMethod())) {
            throw new org.springframework.web.server.ResponseStatusException(HttpStatus.METHOD_NOT_ALLOWED);
        }
        String token = exportGrants.consume("action-export", grant, "", String.class);
        var issuer = token == null ? null : io.ontomato.dataengine.util.SaTokenSession.getUserByToken(token);
        if (issuer == null) {
            throw new org.springframework.web.server.ResponseStatusException(HttpStatus.UNAUTHORIZED);
        }
        byte[] bytes = actionService.exportActionsFor(issuer);
        return ResponseEntity.ok().cacheControl(org.springframework.http.CacheControl.noStore())
                .header("Referrer-Policy", "no-referrer")
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"actions.zip\"")
                .contentType(MediaType.APPLICATION_OCTET_STREAM)
                .body(bytes);
    }

	private static final long MAX_IMPORT_FILE_BYTES = 10L * 1024L * 1024L;

	@PostMapping("/action/import")
	@ResponseBody
	public JSONObject importActions(@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
			@RequestParam("file") MultipartFile file) {
		JSONObject ret = new JSONObject();
		try {
			if (file.getSize() > MAX_IMPORT_FILE_BYTES) {
				ret.put("success", false);
				ret.put("message", "File size exceeds 10MB limit");
				return ret;
			}
			ret = actionService.importActions(file.getBytes(), lang);
		} catch (Exception e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@PostMapping("/action/find")
    @ResponseBody
    public JSONObject find(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			String question = param.getString("question");
			String className = param.getString("className");
			List<Action> actions;
			if (question == null || "".equals(question.trim())) {
				actions = actionService.queryList(Action.STATUS_PUBLISHED, null, className, user.getDomainId());
			} else {
				actions = actionService.find(question.trim(), className, user.getDomainId());
			}
			JSONArray actionDefs = new JSONArray();
            var subject = authorization.subject(user);
            for (Action action : actions) {
                if (!Action.STATUS_PUBLISHED.equals(action.getStatus()) || action.getFunction() == null
                        || !authorization.standalone(subject, action, ExecutionTarget.LIVE).admitted()) continue;
                JSONObject actionDef = new JSONObject();
                boolean hasFileParam = Parameter.hasFileParameter(action.getFunction().getParameters());
				actionDef.put("id", action.getId());
				actionDef.put("name", action.getName());
                actionDef.put("description", action.getDescription());
                actionDef.put("status", action.getStatus());
				actionDef.put("parameters", action.getFunction().getParameters());
				actionDef.put("returnDef", action.getFunction().getReturnDef());
				actionDef.put("definition", JSONObject.of("affects", executionAffects(action)));
                actionDef.put("agentAvailable", true);
                if (hasFileParam) {
                    ActionFileLimits limits = ActionFileLimits.current();
                    actionDef.put("maxFileBytes", limits.maxFileBytes());
                    actionDef.put("maxTotalFileBytes", limits.maxTotalBytes());
                }
				actionDefs.add(actionDef);
			}
			ret.put("success", true);
			ret.put("data", actionDefs);
		} catch (Exception e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
	/**
	 * An Action's form: without {@code values} its fields and their initial text from the bound {@code parameters};
	 * with them the field errors, or the typed parameters that {@code /action/execute} then takes.
	 */
	@PostMapping("/action/form")
    @ResponseBody
    public JSONObject form(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param,
            jakarta.servlet.http.HttpServletRequest request) {
		JSONObject ret = new JSONObject();
		try {
			JSONObject bound = param.getJSONObject("parameters");
			JSONArray readOnly = param.getJSONArray("readOnlyParameters");
            User user = SystemUtils.getCurUser();
            var permission = identityService.getCurrentUserDataPermission();
            var target = agentExecutionScope.target(request, user, permission, ExecutionTarget.LIVE);
            ret.put("data", actionService.form(param.getString("id"), bound == null ? new JSONObject() : bound,
					param.getJSONObject("values"), readOnly == null ? List.of() : readOnly.toJavaList(String.class),
					lang, user, permission, target));
			ret.put("success", true);
		} catch (DataAdapterUpstreamAuthException e) {
			throw e;
		} catch (OwnerRefusal e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			e.writeTo(ret);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

	@PostMapping(value = "/action/trial", consumes = "!" + MediaType.MULTIPART_FORM_DATA_VALUE)
	public JSONObject trial(@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, defaultValue = "en") String lang,
			jakarta.servlet.http.HttpServletRequest executionRequest,
			@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			if (!(param.get("id") instanceof String id) || id.isBlank())
				throw new OwnerRefusal("ACTION_TRIAL_INVALID", "id: expected a nonempty action id");
			JSONObject sample = trialObject(param, "sample");
			JSONObject parameters = trialObject(param, "parameters");
			User user = SystemUtils.getCurUser();
			Action action = ownedAction(id, user.getDomainId());
			JSONObject preparedParams = parameters;
			if (action != null && action.getFunction() != null) {
				preparedParams = ActionExecutionFiles.prepare(
						action.getFunction(), parameters, null, List.of(), "ACTION_TRIAL_INVALID").params();
			}
			ret.put("data", actionTrials.trialSavedAction(id, sample, preparedParams, lang, user,
					identityService.getCurrentUserDataPermission(), executionTimeout(user),
					callerCredential(executionRequest)));
			ret.put("success", true);
		} catch (DataAdapterUpstreamAuthException e) {
			throw e;
		} catch (OwnerRefusal e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			e.writeTo(ret);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

	@PostMapping(value = "/action/trial", consumes = MediaType.MULTIPART_FORM_DATA_VALUE)
	public JSONObject trialMultipart(
			@RequestHeader(value = ControllerConst.LANG_HEADER_KEY, defaultValue = "en") String lang,
			jakarta.servlet.http.HttpServletRequest executionRequest) {
		JSONObject ret = new JSONObject();
		ActionFileLimits limits = ActionFileLimits.current();
		var sizeMessages = ActionMultipartParser.localizedMessages(key -> langService.get(lang, key));
		try (var parsed = ActionMultipartParser.parse(executionRequest, limits, "ACTION_TRIAL_INVALID", sizeMessages)) {
			String id = parsed.field("id");
			if (id == null || id.isBlank())
				throw new OwnerRefusal("ACTION_TRIAL_INVALID", "id: expected a nonempty action id");
			JSONObject sample = parseTrialJsonObject(parsed.field("sample"), "sample");
			JSONObject parameters = parseTrialJsonObject(parsed.field("parameters"), "parameters");
			String fileMapJson = parsed.field("fileMap");
			User user = SystemUtils.getCurUser();
			Action action = ownedAction(id, user.getDomainId());
			if (action == null)
				throw new OwnerRefusal("ACTION_NOT_FOUND", langService.get(lang, "Action.notFound"));
			if (action.getFunction() == null)
				throw new OwnerRefusal("ACTION_TRIAL_INVALID", langService.get(lang, "Action.functionMissing"));
			ActionExecutionFiles.Prepared prepared = ActionExecutionFiles.prepareInputs(
					action.getFunction(), parameters, fileMapJson, parsed.files(), "ACTION_TRIAL_INVALID",
					limits, sizeMessages);
			ret.put("data", prepared.files().isEmpty()
					? actionTrials.trialSavedAction(id, sample, prepared.params(), lang, user,
							identityService.getCurrentUserDataPermission(), executionTimeout(user),
							callerCredential(executionRequest))
					: actionTrials.trialSavedAction(id, sample, prepared.params(), lang, user,
							identityService.getCurrentUserDataPermission(), executionTimeout(user),
							callerCredential(executionRequest), prepared.files()));
			ret.put("success", true);
		} catch (DataAdapterUpstreamAuthException e) {
			throw e;
		} catch (OwnerRefusal e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			e.writeTo(ret);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

	private static JSONObject parseTrialJsonObject(String raw, String field) {
		if (raw == null || raw.isBlank()) return null;
		Object parsed;
		try {
			parsed = com.alibaba.fastjson2.JSON.parse(raw);
		} catch (RuntimeException error) {
			throw new OwnerRefusal("ACTION_TRIAL_INVALID", field + ": expected a JSON object");
		}
		if (!(parsed instanceof JSONObject obj))
			throw new OwnerRefusal("ACTION_TRIAL_INVALID", field + ": expected an object");
		return obj;
	}

	private static JSONObject trialObject(JSONObject body, String field) {
		Object value = body.get(field);
		if (value != null && !(value instanceof Map<?, ?>))
			throw new OwnerRefusal("ACTION_TRIAL_INVALID", field + ": expected an object");
		return body.getJSONObject(field);
	}

	private int executionTimeout(User user) {
		BusinessConfig config = businessConfigService.get(user.getDomainId());
		return Math.max(1, (int) (config.getDslCookerTimeout() / 60000));
	}
    /** JSON callers share Action admission without treating large parameters as multipart form fields. */
    public record JsonExecutionRequest(String id, Object param) {}

    @PostMapping(value = "/action/execute", consumes = MediaType.APPLICATION_JSON_VALUE)
    public JSONObject executeJson(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang,
            jakarta.servlet.http.HttpServletRequest executionRequest, @RequestBody JsonExecutionRequest body) {
        String id = body.id();
        if (id == null || id.isBlank()) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected an Action id and parameters");
        }
        Object parameters = body.param();
        if (!(parameters instanceof Map<?, ?>) && !(parameters instanceof String)) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Action parameters must be an object or JSON object string");
        }
        String serialized = parameters instanceof String text ? text : JSONObject.toJSONString(parameters,
                com.alibaba.fastjson2.JSONWriter.Feature.LargeObject,
                com.alibaba.fastjson2.JSONWriter.Feature.WriteMapNullValue);
        try {
            if (!(com.alibaba.fastjson2.JSON.parse(serialized) instanceof JSONObject))
                throw new IllegalArgumentException();
        } catch (RuntimeException invalid) {
            throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Action parameters must be a JSON object");
        }
        return execute(lang, executionRequest, id, serialized, null, null);
    }

	@PostMapping("/action/execute")
    @ResponseBody
    public JSONObject executeHttp(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang,
    		jakarta.servlet.http.HttpServletRequest executionRequest) {
		PreviewExecution.refuseActionExecution(executionRequest);
		String contentType = executionRequest.getContentType();
		if (contentType == null || !contentType.toLowerCase(java.util.Locale.ROOT).startsWith("multipart/")) {
			String id = executionRequest.getParameter("id");
			String paramJson = executionRequest.getParameter("param");
			if (id == null) {
				throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Required parameter 'id' is not present");
			}
			if (paramJson == null) {
				throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Required parameter 'param' is not present");
			}
			return execute(lang, executionRequest, id, paramJson, executionRequest.getParameter("fileMap"), null);
		}
		ActionFileLimits limits = ActionFileLimits.current();
		var sizeMessages = ActionMultipartParser.localizedMessages(key -> langService.get(lang, key));
		try (var parsed = ActionMultipartParser.parse(executionRequest, limits, "ACTION_FILE_INVALID", sizeMessages)) {
			String id = parsed.field("id");
			String paramJson = parsed.field("param");
			if (id == null) {
				throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Required parameter 'id' is not present");
			}
			if (paramJson == null) {
				throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Required parameter 'param' is not present");
			}
			return executeInternal(lang, executionRequest, id, paramJson, parsed.field("fileMap"), parsed.files(), limits, sizeMessages);
		} catch (DataAdapterUpstreamAuthException e) {
			throw e;
		} catch (OwnerRefusal e) {
			if (e instanceof ActionAuthorization.Denied denied) throw denied;
			JSONObject ret = new JSONObject();
			e.writeTo(ret);
			return ret;
		} catch (ResponseStatusException e) {
			throw e;
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			JSONObject ret = new JSONObject();
			ret.put("success", false);
			ret.put("message", e.getMessage());
			io.ontomato.dataengine.service.ExecutionTarget.failure(ret, e);
			return ret;
		}
	}

	public JSONObject execute(String lang,
			jakarta.servlet.http.HttpServletRequest executionRequest,
			String id,
			String paramJson,
			String fileMapJson,
			List<MultipartFile> files) {
		List<ActionExecutionFiles.InputFile> inputs = files == null
				? List.of()
				: files.stream().map(ActionExecutionFiles.InputFile::fromMultipart).toList();
		return executeInternal(lang, executionRequest, id, paramJson, fileMapJson, inputs,
				ActionFileLimits.current(), ActionMultipartParser.localizedMessages(key -> langService.get(lang, key)));
	}

    private JSONObject executeInternal(String lang,
    		jakarta.servlet.http.HttpServletRequest executionRequest,
    		String id,
    		String paramJson,
    		String fileMapJson,
    		List<ActionExecutionFiles.InputFile> files,
    		ActionFileLimits limits,
    		ActionMultipartParser.SizeMessages sizeMessages) {
		JSONObject ret = new JSONObject();
		PreviewExecution.refuseActionExecution(executionRequest);
		try {
			UserDataPermission curUserDataPermission = identityService.getCurrentUserDataPermission();
	    	User user = SystemUtils.getCurUser();
			var path = caseExecutionGuard.resolve(executionRequest, id, paramJson, user);
			boolean hasUploads = (files != null && !files.isEmpty()) || (fileMapJson != null && !fileMapJson.isBlank());
            if (path instanceof WorkflowStep && hasUploads)
                throw new ActionAuthorization.Denied("WORKFLOW_STEP_FORBIDDEN", "Workflow steps do not accept uploaded files.");
			Action action = ownedAction(id, user.getDomainId());
			JSONObject p = paramJson == null || paramJson.isBlank() ? new JSONObject() : JSONObject.parseObject(paramJson);
			List<ActionExecutionFiles.UploadedFile> uploadedFiles = List.of();
			if (action != null && action.getFunction() != null) {
				ActionExecutionFiles.Prepared prepared = ActionExecutionFiles.prepareInputs(
						action.getFunction(), p, fileMapJson, files, "ACTION_FILE_INVALID", limits, sizeMessages);
				p = prepared.params();
				uploadedFiles = prepared.files();
			} else if (hasUploads) {
				throw new OwnerRefusal("ACTION_NOT_FOUND", langService.get(lang, "Action.notFound"));
			}
			int timeoutMinutes = executionTimeout(user);
			var target = agentExecutionScope.target(executionRequest, user, curUserDataPermission, ExecutionTarget.LIVE);
			var credential = callerCredential(executionRequest, path);
			PythonExecuteResult result = uploadedFiles.isEmpty()
					? actionService.execute(id, p, lang, user, curUserDataPermission, timeoutMinutes, target, path, credential)
					: actionService.execute(id, p, lang, user, curUserDataPermission, timeoutMinutes, target, path, credential, uploadedFiles);
			if (result.getError() != null && !"".equals(result.getError().trim())) {
				throw new Exception(result.getError());
			}
			ret.put("success", true);
			ret.put("data", result);
		} catch (DataAdapterUpstreamAuthException e) {
			throw e;
		} catch (OwnerRefusal e) {
            if (e instanceof ActionAuthorization.Denied denied) throw denied;
			e.writeTo(ret);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", e.getMessage());
            if (e instanceof org.springframework.web.server.ResponseStatusException denied && denied.getStatusCode().value() == 403) {
                ((ServletRequestAttributes) RequestContextHolder.currentRequestAttributes()).getResponse().setStatus(403);
                ret.put("code", 403);
            }
            io.ontomato.dataengine.service.ExecutionTarget.failure(ret,e);
		}
		return ret;
	}

	private static String callerToken(jakarta.servlet.http.HttpServletRequest request) {
		String token = request.getHeader("tk");
		if (token == null || token.isBlank()) {
			String authorization = request.getHeader("Authorization");
			if (authorization != null && authorization.regionMatches(true, 0, "Bearer ", 0, 7))
				token = authorization.substring(7);
		}
		return token == null || token.isBlank() ? null : token.trim();
	}

	/**
	 * Preserve the credential kind that authenticated this request. API-key requests are bound by
	 * the HTTP authentication filter, while interactive standalone calls keep using a login token;
	 * workflow steps are non-interactive and never forward an interactive session token.
	 */
	private ActionCallerCredential callerCredential(jakarta.servlet.http.HttpServletRequest request) {
		return callerCredential(request, new Standalone());
	}

	private ActionCallerCredential callerCredential(jakarta.servlet.http.HttpServletRequest request, ActionPath path) {
		if (ApiKeyRequest.from(request) != null) {
			String header = ssoProps == null || !StringUtils.hasText(ssoProps.getApiKeyHeaderName())
					? "X-API-Key"
					: ssoProps.getApiKeyHeaderName();
			return ActionCallerCredential.ofApiKey(request.getHeader(header));
		}
		if (path instanceof WorkflowStep) {
			return ActionCallerCredential.none();
		}
		return ActionCallerCredential.ofToken(callerToken(request));
	}

	/** The action's creator and reviewer ids become the names a reader sees; a missing subject stays null. */
	private ObjectNode withDisplay(Action action, Map<String, String> names, String lang) {
		return withDisplay(action, names, lang, actionTrialStore.latest(action));
	}

	private ObjectNode withDisplay(Action action, Map<String, String> names, String lang, ActionTrialStore.TrialSummary latest) {
		ObjectNode item = objectMapper.valueToTree(action);
		item.put("createdByName", names.get(action.getCreatedBy()));
		item.put("reviewedByName", names.get(action.getReviewedBy()));
		item.put("statusLabel", statusLabel(action.getStatus(), lang));
		item.put("originLabel", originLabel(action.getOrigin(), lang));
		String trialStatus = actionTrialStore.statusCode(latest);
		var block = actionTrialStore.publishBlock(action, latest, lang);
		item.put("trialStatus", trialStatus);
		item.put("trialStatusLabel", langService.get(lang, "Action.sandboxTrial." + trialStatus));
		item.put("lastTrialAt", latest == null ? null : latest.testedAt().toString());
		item.put("lastTrialResult", "passed".equals(trialStatus) ? latest.result() : null);
		item.put("lastTrialError", "failed".equals(trialStatus) ? latest.error() : null);
		item.put("lastTrialErrorCode", "failed".equals(trialStatus) ? latest.errorCode() : null);
		item.put("lastTrialErrorDetail", "failed".equals(trialStatus) ? latest.errorDetail() : null);
		item.put("publishBlockedCode", block == null ? null : block.code());
		item.put("publishBlockedReason", block == null ? null : block.reason());
		item.put("explanationStatus", FunctionExplanationStatus.statusOf(explanationStatus, action.getFunction()));
		item.put("explanationError", FunctionExplanationStatus.visibleError(explanationStatus, action.getFunction()));
		Function fn = action.getFunction();
		List<String> frozenWriteClasses = fn == null ? null : fn.getFrozenWriteClasses();
		List<String> explainedWriteClasses = FunctionPackage.isExplanationReady(fn)
				? ActionDefinitionProjector.writeClasses(fn.getCodeSegments())
				: null;
		List<String> effectiveWriteClasses = ABCProgramServiceImpl.writeClassScope(action);
		boolean writeScopeDrift = frozenWriteClasses != null && explainedWriteClasses != null
				&& !java.util.Set.copyOf(frozenWriteClasses).equals(java.util.Set.copyOf(explainedWriteClasses));
		item.set("frozenWriteClasses", objectMapper.valueToTree(frozenWriteClasses));
		item.set("explainedWriteClasses", objectMapper.valueToTree(explainedWriteClasses));
		item.set("effectiveWriteClasses", objectMapper.valueToTree(effectiveWriteClasses));
		item.put("writeScopeDrift", writeScopeDrift);
		item.put("writeScopeDriftDetail", writeScopeDrift
				? writeScopeDriftDetail(explainedWriteClasses, frozenWriteClasses, lang) : null);
		labelKinds(item.path("codeSegments"), lang);
		labelKinds(item.path("definition").path("effects"), lang);
		return item;
	}

	private static Object executionAffects(Action action) {
		Function function = action.getFunction();
		if (function != null) {
			if (Action.STATUS_PUBLISHED.equals(action.getStatus())) {
				return ABCProgramServiceImpl.writeClassScope(action);
			}
			if (FunctionPackage.isExplanationReady(function)) {
				return ABCProgramServiceImpl.writeClassScope(action);
			}
		}
		return action.getDefinition() == null ? List.of() : action.getDefinition().get("affects");
	}

	private String writeScopeSummaryLabel(Action action, String lang) {
		Function fn = action.getFunction();
		if (fn == null) return null;
		boolean published = Action.STATUS_PUBLISHED.equals(action.getStatus());
		boolean known = published ? fn.getFrozenWriteClasses() != null : FunctionPackage.isExplanationReady(fn);
		if (!known) return null;
		List<String> scope = ABCProgramServiceImpl.writeClassScope(action);
		if (scope.isEmpty()) {
			return langService.get(lang, "Action.writeScopeNone");
		}
		String separator = lang != null && lang.toLowerCase(java.util.Locale.ROOT).startsWith("zh") ? "、" : ", ";
		String joined = String.join(separator, scope);
		String template = langService.get(lang, "Action.writeScopeSummary");
		if (template != null && template.contains("{0}")) return template.replace("{0}", joined);
		return (template == null || template.isBlank() ? "Action.writeScopeSummary" : template) + ": " + joined;
	}

	private String writeScopeDriftDetail(List<String> explained, List<String> frozen, String lang) {
		String separator = lang != null && lang.toLowerCase(java.util.Locale.ROOT).startsWith("zh") ? "、" : ", ";
		String none = langService.get(lang, "panels.action.trial.writeScopeNone");
		String explainedText = explained == null || explained.isEmpty() ? none : String.join(separator, explained);
		String frozenText = frozen == null || frozen.isEmpty() ? none : String.join(separator, frozen);
		String template = langService.get(lang, "Action.writeScopeDriftDetail");
		if (template != null && template.contains("{0}")) {
			return template.replace("{0}", explainedText).replace("{1}", frozenText);
		}
		return (template == null || template.isBlank() ? "Action.writeScopeDriftDetail" : template)
				+ " (" + explainedText + " / " + frozenText + ")";
	}

	/** Each explained code segment at every depth, and each derived effect, named by its kind in the reader's language. */
	private void labelKinds(JsonNode items, String lang) {
		for (JsonNode node : items) {
			ObjectNode item = (ObjectNode) node;
			item.put("kindLabel", langService.get(lang, "ActionSegment.kind." + item.path("kind").asText()));
			labelKinds(item.path("segs"), lang);
			labelKinds(item.path("trySegs"), lang);
			for (JsonNode group : item.path("catchs")) labelKinds(group.path("segs"), lang);
			for (JsonNode group : item.path("branchArms")) labelKinds(group.path("segs"), lang);
		}
	}

	private ArrayNode withDisplay(List<Action> actions, String domainId, String lang) {
		Map<String, String> names = subjectNames(domainId, actions);
		ArrayNode items = objectMapper.createArrayNode();
		var trials = actionTrialStore.latestByActions(domainId, actions);
		for (Action action : actions) items.add(withDisplay(action, names, lang, trials.get(action.getId())));
		return items;
	}

	private Map<String, String> subjectNames(String domainId, List<Action> actions) {
		var ids = actions.stream().flatMap(row -> Stream.of(row.getCreatedBy(), row.getReviewedBy()))
				.filter(Objects::nonNull).collect(Collectors.toSet());
		return subjectDirectory.displayNamesInDomain(domainId, ids);
	}

	private String statusLabel(String status, String lang) {
		if (status == null) return null;
		return switch (status) {
			case Action.STATUS_PENDING_REVIEW -> langService.get(lang, "PanelForm.status.pendingReview");
			case Action.STATUS_PUBLISHED -> langService.get(lang, "PanelForm.status.published");
			case Action.STATUS_UNUSED -> langService.get(lang, "PanelForm.status.unused");
			default -> status;
		};
	}

	private String originLabel(String origin, String lang) {
		if (origin == null) return null;
		return switch (origin) {
			case Action.ORIGIN_SYSTEM -> langService.get(lang, "PanelForm.origin.system");
			case Action.ORIGIN_USER -> langService.get(lang, "PanelForm.origin.user");
			default -> origin;
		};
	}
	
}
