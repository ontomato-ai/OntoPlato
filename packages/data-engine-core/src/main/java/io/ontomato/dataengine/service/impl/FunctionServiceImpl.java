package io.ontomato.dataengine.service.impl;

import io.ontomato.dataengine.service.authorization.ObjectSave;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.service.authorization.CapabilityDefinitions;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.Selection;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.ObjectTarget;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import static io.ontomato.dataengine.service.authorization.CapabilityDefinitions.access;
import static io.ontomato.dataengine.service.authorization.CapabilityDefinitions.functionKind;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.FunctionFile;
import io.ontomato.dataengine.dao.ActionDao;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.dao.MetricViewDao;
import io.ontomato.dataengine.service.FunctionCodeExplanationService;
import io.ontomato.dataengine.service.FunctionPackage;
import io.ontomato.dataengine.service.QuerySourceAnalysis;
import io.ontomato.dataengine.service.FunctionDefinitionWriter;
import io.ontomato.dataengine.service.agent.OntologyAgentStore.Owner;
import io.ontomato.dataengine.service.scheduling.OntologyScheduleReferences;
import java.util.Objects;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.transaction.support.TransactionTemplate;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.FunctionForm;
import io.ontomato.dataengine.service.FunctionService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.MetricViewForm;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.sys.panel.GovernancePanelCopy;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.service.PanelFormFields;
import jakarta.annotation.PostConstruct;
import java.util.HashSet;
import java.util.List;
import java.util.Optional;
import java.util.Map;
import java.util.Set;
import java.util.function.Predicate;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

@Slf4j
@Service
public class FunctionServiceImpl implements FunctionService {

  @Autowired private AdminService adminService;

  @Autowired private LangService langService;

  @Autowired private CoreAssetProductReferences productReferences;

  @Autowired private FunctionDao functionDao;
  @Autowired private CapabilityDefinitions definitions;
  @Autowired private AuthorizationPolicies firstPublication;

  @Autowired private MetricViewDao metricViewDao;

  @Autowired private ActionDao actionDao;

  @Autowired private OntologyScheduleReferences scheduledTasks;

  @Autowired(required = false) private FunctionCodeExplanationService explanationService;
  @Autowired private FunctionExplanations explanations;
  @Autowired private PlatformTransactionManager transactionManager;

  @PostConstruct
	public void initService() {
    	// Periodically clean up unreferenced read functions from 12 hours ago
    	new Thread(new Runnable() {
			@Override
			public void run() {
				Long timeoutTimeRange = 12 * 60 * 60 * 1000L;
				while (true) {
					try {
						Long now = System.currentTimeMillis();
						List<Function> functions = functionDao.queryList(Function.OPERATION_READ, null, null);
	                    Set<String> functionIds = metricViewDao.referencedFunctionIds();
					for (Function function : functions) {
							if (!Function.ORIGIN_SYSTEM.equals(function.getOrigin())) {
								if (!functionIds.contains(function.getId())) {
									if (now - function.getModifyTimestamp() > timeoutTimeRange) {
										deleteExpiredUnreferencedFunction(function);
									}
								}
							}
						}
					} catch (Exception e) {
						log.error(e.getMessage(), e);
					}
					try {
						Thread.sleep(60000L);
					} catch (Exception e) {}
				}
			}
    	}).start();
    	// Periodically clean up unreferenced write functions from 12 hours ago
    	new Thread(new Runnable() {
			@Override
			public void run() {
				Long timeoutTimeRange = 12 * 60 * 60 * 1000L;
				while (true) {
					try {
						Long now = System.currentTimeMillis();
						List<Function> functions = functionDao.queryList(Function.OPERATION_WRITE, null, null);
						Set<String> functionIds = new HashSet<String>();
						for (Object[] o : actionDao.queryList(null, null, null, null)) {
							String functionId = (String)o[1];
							functionIds.add(functionId);
						}
						functionIds.addAll(scheduledTasks.referencedFunctions());
						for (Function function : functions) {
							if (!Function.ORIGIN_SYSTEM.equals(function.getOrigin())) {
								if (!functionIds.contains(function.getId())) {
									if (now - function.getModifyTimestamp() > timeoutTimeRange) {
										deleteExpiredUnreferencedFunction(function);
									}
								}
							}
						}
					} catch (Exception e) {
						log.error(e.getMessage(), e);
					}
					try {
						Thread.sleep(60000L);
					} catch (Exception e) {}
				}
			}
    	}).start();
    }

  void deleteExpiredUnreferencedFunction(Function function) {
    if (productReferences.isReferenced(function.getDomainId(), Asset.FUNCTION, function.getId())) {
      log.info("Skipping cleanup of Function {} in domain {} because products reference it",
          function.getId(), function.getDomainId());
      return;
    }
    functionDao.delete(function.getId());
    retireFunction(function);
  }

  @Override
    public Function save(Function function, String explanationRef, String lang, Selection publication) {
        function.setScope(Function.SCOPE_DOMAIN);
        requireEditableOperation(function);
        FunctionForm.requireValidLengths(function, "", lang, langService);
        // Normal saves never trust explanation or lineage fields submitted in the request body.
        FunctionDefinitionWriter.clearExplanation(function);
        if (explanationRef == null || explanationRef.isBlank()) explainBeforePublishing(function, publication, lang);
        return new TransactionTemplate(transactionManager).execute(status -> saveLocked(function, explanationRef, lang, publication));
    }

    /**
     * A save that publishes the function explains its files before the save transaction starts, since that can
     * take minutes; the transaction then only checks that the explanation is ready.
     */
    private void explainBeforePublishing(Function function, Selection publication, String lang) {
        Function stored = function.getId() == null ? null : functionDao.queryById(function.getId());
        boolean publishes = function.getId() == null
                ? !Function.OPERATION_READ.equals(function.getOperation()) || publication != null
                : stored != null && (stored.isPublished() || publication != null);
        if (!publishes) return;
        var subject = definitions.current();
        if (stored == null) definitions.require(subject, ObjectSave.request(functionKind(function.getOperation())));
        else requireEditable(function, stored, subject, lang);
        function.setFiles(acceptFiles(function, lang));
        if (!FunctionPackage.isPureDsl(function.getFiles(), function.getParameters())) explanations.ensure(function, lang);
    }

    private Function saveLocked(Function function, String explanationRef, String lang, Selection publication) {
        var subject = definitions.current();
        var kind = functionKind(function.getOperation());
        boolean firstPublish = false;
        Function stored = null;
        if (function.getId() == null) {
            definitions.require(subject, ObjectSave.request(kind));
            function.setCreatedBy(subject.identity().userId());
            function.setOrigin(Function.ORIGIN_USER);
            boolean read = Function.OPERATION_READ.equals(function.getOperation());
            function.setPublished(!read || publication != null);
            firstPublish = read && function.isPublished();
        } else {
            functionDao.lock(function.getId());
            stored = functionDao.queryById(function.getId());
            requireEditable(function, stored, subject, lang);
            function.setOrigin(stored.getOrigin());
            function.setCreatedBy(stored.getCreatedBy());
            function.setCreateTimestamp(stored.getCreateTimestamp());
            firstPublish = !stored.isPublished() && publication != null;
            function.setPublished(stored.isPublished() || firstPublish);
        }
        Owner owner = new Owner(subject.identity().userId(), function.getDomainId());
        Function saved = saveUserFunction(function, stored, explanationRef, owner, lang);
        if (firstPublish) firstPublication.grantUse(subject, access(saved, Verb.USE).target(), publication);
        if (explanationService != null && explanations != null) explanations.schedule(saved, lang);
        return saved;
    }

    @Override
    public Function insertDomainConfig(Function function, String lang) {
        if (Function.ORIGIN_SYSTEM.equals(function.getOrigin()) || function.getSourceArtifact() != null)
            throw new OwnerRefusal("FUNCTION_SYSTEM_OWNED",
                    "System-owned Functions are managed by their own installer or publication service");
        requireEditableOperation(function);
        FunctionForm.requireValidParametersForOperation(function, "", lang, langService);
        if (functionDao.queryByIds(java.util.Set.of(function.getId())).containsKey(function.getId()))
            throw new IllegalArgumentException("Function ID is already in use");
        Map<String, Object> rule = adminService == null ? null : adminService.getJSONRule(function.getDomainId());
        FunctionDefinitionWriter.prepareForPersistence(function, domainClassDefs(rule), QuerySourceAnalysis.relationships(rule), lang);
        return functionDao.save(function, lang);
    }

    private static void requireEditableOperation(Function function) {
        if (!Function.OPERATION_READ.equals(function.getOperation()) && !Function.OPERATION_WRITE.equals(function.getOperation()))
            throw new IllegalArgumentException("Function.operation: expected OPERATION_READ or OPERATION_WRITE");
    }

    /** Refuses a save that may not replace the stored function. */
    private void requireEditable(Function function, Function stored, SubjectContext subject, String lang) {
        if (stored == null || !function.getDomainId().equals(stored.getDomainId()))
            throw new OwnerRefusal("FUNCTION_NOT_FOUND", langService.get(lang, "Function.notFound"));
        if (Function.OPERATION_PRODUCT.equals(stored.getOperation()))
            throw new OwnerRefusal("FUNCTION_PRODUCT_IMMUTABLE", langService.get(lang, "PanelForm.readOnly.product"));
        definitions.requireSave(subject, functionKind(stored.getOperation()), access(stored, Verb.EDIT));
        if (Function.ORIGIN_SYSTEM.equals(stored.getOrigin()))
            throw new OwnerRefusal("FUNCTION_SYSTEM", langService.get(lang, "Function.cannotModifySystem"));
        if (!stored.getOperation().equals(function.getOperation()))
            throw new OwnerRefusal("FUNCTION_OPERATION_IMMUTABLE", langService.get(lang, "PanelForm.readOnly.operation"));
        isReferenced(function.getId(), lang);
    }

    private static List<FunctionFile> acceptFiles(Function function, String lang) {
        try {
            return FunctionPackage.accept(function.getFiles(), function.getParameters(), lang);
        } catch (IllegalArgumentException error) {
            throw new OwnerFieldRefusal("FUNCTION_FILES_INVALID", "/files", "invalid_object", error.getMessage());
        }
    }

    @SuppressWarnings("unchecked")
    private Function saveUserFunction(Function function, Function stored, String explanationRef, Owner owner, String lang) {
        FunctionForm.requireValidParametersForOperation(function, "", lang, langService);
        JSONObject requestedLabels = function.getReturnDef() == null ? null : function.getReturnDef().getColumnLabels();
        List<FunctionFile> files = acceptFiles(function, lang);
        function.setFiles(files);
        String newHash = FunctionPackage.hash(files);
        boolean read = Function.OPERATION_READ.equals(function.getOperation());
        if (!read) {
            if (function.getReturnDef() != null) {
                function.getReturnDef().setClassNames(null);
            }
            function.setFrozenWriteClasses(stored == null ? null : stored.getFrozenWriteClasses());
        }

        if (stored != null && Objects.equals(stored.getCodeHash(), newHash) && FunctionCodeExplanationValidator.ready(stored)) {
            function.setCodeSegments(stored.getCodeSegments());
            function.setBusinessMeaning(stored.getBusinessMeaning());
            function.setCodeHash(stored.getCodeHash());
            function.setExplanationVersion(stored.getExplanationVersion());
            if (read) {
                JSONObject graph = JSON.parseObject(JSON.toJSONString(
                        stored.getReturnDef().getSourceAnalysis(), Feature.WriteMapNullValue));
                if (requestedLabels != null && !requestedLabels.isEmpty()) {
                    try {
                        FunctionPackage.applyLabels(graph, requestedLabels);
                    } catch (IllegalArgumentException error) {
                        throw new OwnerFieldRefusal("FUNCTION_COLUMN_LABELS_INVALID", "/returnDef/columnLabels", "invalid_object", error.getMessage());
                    }
                }
                FunctionDefinitionWriter.applyReadSourceAnalysis(function, graph);
            }
        } else if (read && FunctionPackage.isPureDsl(files, function.getParameters())) {
            Map<String, Object> rule = adminService == null ? null : adminService.getJSONRule(function.getDomainId());
            List<Map<String, Object>> classDefs = domainClassDefs(rule);
            try {
                var det = FunctionPackage.buildPureDslExplanation(files, requestedLabels, classDefs,
                        QuerySourceAnalysis.relationships(rule), lang);
                function.setCodeSegments(det.codeSegments());
                function.setBusinessMeaning(det.businessMeaning());
                function.setCodeHash(det.codeHash());
                function.setExplanationVersion(det.explanationVersion());
                FunctionDefinitionWriter.applyReadSourceAnalysis(function, det.sourceAnalysis());
            } catch (IllegalArgumentException error) {
                throw new OwnerFieldRefusal("FUNCTION_FILES_INVALID", "/files", "invalid_object", error.getMessage());
            }
        } else if (explanationRef != null && !explanationRef.isBlank()) {
            if (explanationService == null) {
                throw new IllegalStateException("FunctionCodeExplanationService is not configured");
            }
            var explained = explanationService.loadVerifiedExplanation(
                    explanationRef, function.getOperation(), files, requestedLabels, owner);
            function.setCodeSegments(explained.codeSegments());
            function.setBusinessMeaning(explained.businessMeaning());
            function.setCodeHash(explained.codeHash());
            function.setExplanationVersion(explained.explanationVersion());
            if (read) {
                FunctionDefinitionWriter.applyReadSourceAnalysis(function, explained.sourceAnalysis());
            }
        } else {
            FunctionCodeExplanationService.ExplainedFunction reused = null;
            if (explanationService != null) {
                try {
                    reused = explanationService.findReusableExplanation(
                            function.getDomainId(), function.getOperation(), files, requestedLabels);
                } catch (IllegalArgumentException error) {
                    throw new OwnerFieldRefusal("FUNCTION_COLUMN_LABELS_INVALID", "/returnDef/columnLabels",
                            "invalid_object", error.getMessage());
                }
            }
            if (reused != null) {
                function.setCodeSegments(reused.codeSegments());
                function.setBusinessMeaning(reused.businessMeaning());
                function.setCodeHash(reused.codeHash());
                function.setExplanationVersion(reused.explanationVersion());
                if (read) {
                    FunctionDefinitionWriter.applyReadSourceAnalysis(function, reused.sourceAnalysis());
                }
            } else if (function.isPublished()) {
                // Explained before the transaction (see explainBeforePublishing); here only readiness is checked.
                String message = langService.get(lang, "Function.publishedNeedsExplanation");
                if (message == null || message.isBlank() || "Function.publishedNeedsExplanation".equals(message)) {
                    message = "Published functions require a verified code explanation before saving.";
                }
                FunctionPackage.requireExplanationReady(function, message);
            }
        }
        return functionDao.save(function, lang);
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> domainClassDefs(Map<String, Object> rule) {
    return rule == null ? List.of() : io.ontomato.dataengine.service.OntologyInterfaceRegistry.readTypes(rule);
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> domainClassDefs(String domainId) {
        Map<String, Object> rule = adminService == null ? null : adminService.getJSONRule(domainId);
        return domainClassDefs(rule);
    }


	private void isReferenced(String functionId, String lang) {
		String reason = referenceReason(functionId, lang);
		if (reason != null) throw new OwnerRefusal("FUNCTION_REFERENCED", reason);
	}

	/** Why a Function cannot change, or null when no MetricView, Action or WriteTask references it. */
	private String referenceReason(String functionId, String lang) {
		if (metricViewDao.referencedFunctionIds().contains(functionId))
			return langService.get(lang, "Function.referencedByMetricView");
		if (actionDao.queryList(null, functionId, null, null).size() > 0)
			return langService.get(lang, "Function.referencedByAction");
		if (scheduledTasks.references(functionId))
			return langService.get(lang, "Function.referencedByWriteTask");
		return null;
	}

  /** Why this Function cannot be deleted, or null when it can: a product, a system Function, or a referenced one. */
	private OwnerRefusal deletionRefusal(Function function, String lang) {
		if (Function.OPERATION_PRODUCT.equals(function.getOperation()))
			return new OwnerRefusal("FUNCTION_PRODUCT_IMMUTABLE", langService.get(lang, "Function.cannotDeleteProduct"));
		OwnerRefusal system = OwnerRefusal.systemAssetDeletion(function.getOrigin(), "FUNCTION_SYSTEM",
				() -> langService.get(lang, "Function.cannotDeleteSystem"));
		if (system != null) return system;
		String reason = referenceReason(function.getId(), lang);
		return reason == null ? null : new OwnerRefusal("FUNCTION_REFERENCED", reason);
	}

  @Override
	@Transactional(rollbackFor = Exception.class)
	public void delete(String id, String domainId, String lang) throws Exception {
		functionDao.lock(id);
		Function function = functionDao.queryById(id);
		if (function == null || !domainId.equals(function.getDomainId())) return;
		if (!Function.OPERATION_PRODUCT.equals(function.getOperation()))
            definitions.require(definitions.current(), access(function, Verb.EDIT));
        OwnerRefusal refusal = deletionRefusal(function, lang);
		if (refusal != null) throw refusal;
		String productRefusal = productReferences.refusal(definitions.current(), Asset.FUNCTION, id, lang, false);
		if (productRefusal != null) throw new OwnerRefusal("FUNCTION_REFERENCED", productRefusal);
		functionDao.delete(id);
		retireFunction(function);
	}

	private void retireFunction(Function function) {
		if (firstPublication == null || function == null || Function.OPERATION_PRODUCT.equals(function.getOperation())) return;
		if (function.getDomainId() == null || function.getDomainId().isBlank() || function.getId() == null || function.getId().isBlank()) return;
		firstPublication.retireObject(new ObjectTarget(
				function.getDomainId(), CapabilityDefinitions.functionKind(function.getOperation()), function.getId()));
	}

  @Override
	public String deleteRefusal(String id, String lang, SubjectContext subject) {
		Function function = functionDao.queryById(id);
		if (function == null || !subject.identity().domainId().equals(function.getDomainId()))
			throw new OwnerRefusal("FUNCTION_NOT_FOUND", langService.get(lang, "Function.notFound"));
		if (!Function.OPERATION_PRODUCT.equals(function.getOperation()))
            definitions.require(subject, access(function, Verb.EDIT));
        OwnerRefusal refusal = deletionRefusal(function, lang);
		return refusal == null ? null : refusal.getMessage();
	}

  @Override
	public Function queryById(String id) {
		return functionDao.queryById(id);
	}

  @Override
  public List<Function> queryList(String operation, String className, String domainId) {
    return functionDao.queryList(operation, className, domainId);
  }

  @Override
  public List<Function> listVisible(String operation, String className, SubjectContext subject) {
    var visible = visibleTo(subject);
    return queryList(operation, className, subject.identity().domainId()).stream().filter(visible).toList();
  }

  @Override
  public Optional<Function> visibleDefinition(String id, SubjectContext subject) {
    return functionDao.queryReadCandidates(subject.identity().domainId(), id).stream()
        .filter(visibleTo(subject)).findFirst();
  }

  @Override
  public List<Function> visibleDefinitions(Set<String> ids, SubjectContext subject) {
    return functionDao.queryReadCandidates(subject.identity().domainId(), ids).stream()
        .filter(visibleTo(subject)).toList();
  }

  @Override
  public List<FunctionDao.ObjectTypeReferences> visibleObjectTypeReferences(String centerId, boolean outgoing, SubjectContext subject) {
    var visible = visibleTo(subject);
    return functionDao.objectTypeReferences(subject.identity().domainId(), centerId, outgoing).stream()
        .filter(row -> visible.test(row.definition())).toList();
  }

  @Override
  public long countVisible(SubjectContext subject) {
    var domainId = subject.identity().domainId();
    var ids = functionDao.queryReadCandidates(domainId).stream()
        .filter(visibleTo(subject)).map(Function::getId).toList();
    return functionDao.countByIds(domainId, ids);
  }

  private Predicate<Function> visibleTo(SubjectContext subject) {
    return function -> Function.OPERATION_PRODUCT.equals(function.getOperation())
        || definitions.canReadStored(subject, function);
  }

  @Override
  public JSONObject form(JSONObject request, String lang, SubjectContext subject) {
    String domainId = subject.identity().domainId();
    JSONObject target = request.getJSONObject("target");
    if (target == null) throw new IllegalArgumentException("target is required");
    String kind = target.getString("kind");
    boolean existing;
    Function function;
    if ("object".equals(kind)) {
      if (!"platform:Function".equals(target.getString("objectType")))
        throw new IllegalArgumentException("target.objectType: expected platform:Function");
      String primaryKey = target.getString("primaryKey");
      if (primaryKey == null || primaryKey.isBlank())
        throw new IllegalArgumentException("target.primaryKey: expected a function id");
      function = functionDao.queryById(primaryKey);
      if (function == null || !domainId.equals(function.getDomainId()))
        throw new OwnerRefusal("FUNCTION_NOT_FOUND", langService.get(lang, "Function.notFound"));
      if (!Function.OPERATION_PRODUCT.equals(function.getOperation()))
          definitions.requireRead(subject, access(function, Verb.USE));
      existing = true;
    } else if ("draft".equals(kind)) {
      var values = request.getJSONObject("values");
      if (values != null && values.getString("operation") != null) {
          definitions.require(subject, ObjectSave.request(functionKind(values.getString("operation"))));
      } else if (!definitions.allows(subject, ObjectSave.request(functionKind(Function.OPERATION_WRITE)))) {
          definitions.require(subject, ObjectSave.request(functionKind(Function.OPERATION_READ)));
      }
      function = FunctionForm.defaultValues().to(Function.class);
      function.setDomainId(domainId);
      existing = false;
    } else {
      throw new IllegalArgumentException("target.kind: expected object or draft");
    }
    JSONObject values = request.getJSONObject("values");
    // A stored Function and a refresh carry no verdict; an incoming draft is checked and its errors returned with it.
    List<ObjectNode> errors = List.of();
    JSONObject current = PanelFormFields.definitionValues(function, !existing);
    FunctionForm.labelColumnsFromAnalysis(current);
    if (values == null) {
      values = current;
    } else {
      // Submitted values are laid over the current definition: a field a draft leaves out keeps its value.
      values = PanelFormFields.withDraft(current, values);
      if (request.get("changedField") == null) errors = FunctionForm.fieldErrors(values, lang, langService);
    }
    String readOnlyReason = null;
    if (Function.ORIGIN_SYSTEM.equals(function.getOrigin()))
      readOnlyReason = langService.get(lang, "Function.cannotModifySystem");
    else if (Function.OPERATION_PRODUCT.equals(function.getOperation()))
      readOnlyReason = langService.get(lang, "PanelForm.readOnly.product");
    else if (function.getId() != null)
      readOnlyReason = referenceReason(function.getId(), lang);
    boolean isRead = Function.OPERATION_READ.equals(values.getString("operation"));
    boolean published = existing && function.isPublished();
    AuthorizationPolicies.FirstPublicationOptions publicationOptions =
        isRead && !published && firstPublication != null
            ? firstPublication.firstPublicationOptions(subject, GovernancePanelCopy.of(lang))
            : null;
    if (request.get("changedField") == null && values.containsKey("publicationAccess") && publicationOptions != null) {
      var pubErrors = MetricViewForm.validatePublicationAccess(
          values.get("publicationAccess"), publicationOptions, lang, langService).errors();
      if (!pubErrors.isEmpty()) {
        var combined = new java.util.ArrayList<>(errors);
        combined.addAll(pubErrors);
        errors = List.copyOf(combined);
      }
    }
    String operationReadOnlyReason = langService.get(lang, "PanelForm.readOnly.operation");
    return FunctionForm.describe(
        values, errors, existing, published, readOnlyReason, operationReadOnlyReason,
        publicationOptions, lang, langService);
  }
}
