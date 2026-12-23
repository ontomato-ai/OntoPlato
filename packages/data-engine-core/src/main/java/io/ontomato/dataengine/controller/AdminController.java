package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementEndpoint;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.KnowledgeEntity;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.service.DataAdapterQueryContexts;
import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.KnowledgeTagConfig;
import io.ontomato.dataengine.paneloperations.PanelOperationCatalog.Declaration;
import io.ontomato.dataengine.paneloperations.PanelOperationCommonCopy;
import io.ontomato.dataengine.panelreads.WorkbenchPanelRead;
import io.ontomato.dataengine.service.OwnerRefusal;
import io.ontomato.dataengine.service.agent.PendingKnowledgeService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.util.DslUtil;
import io.ontomato.dataengine.util.SystemUtils;

import lombok.extern.slf4j.Slf4j;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Bean;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.ResponseBody;
import org.springframework.web.bind.annotation.RestController;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.OntologyModelService;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.config.ControllerConst;
import org.springframework.web.bind.annotation.RequestHeader;

import static io.ontomato.dataengine.controller.BusinessKnowledgePanelOperations.*;

@Slf4j
@RestController
@Owned
public class AdminController {

    @Component
    static final class Operations implements ManagementOperations.Contributor {
        static final String KNOWLEDGE_READ = "business-knowledge.read";
        static final String KNOWLEDGE_CHANGE = "business-knowledge.change";
        @Override
        public java.util.List<ManagementOperations.Operation> managementOperations() {
            return java.util.List.of(
                    new ManagementOperations.Operation(KNOWLEDGE_READ, "Read business knowledge", ManagementOperations.Access.READ),
                    new ManagementOperations.Operation(KNOWLEDGE_CHANGE, "Change business knowledge", ManagementOperations.Access.CHANGE));
        }
    }


	@Autowired
	private AdminService adminService;

    @Autowired
    private KnowledgeService knowledgeService;

    @Autowired
    private io.ontomato.dataengine.service.WorkbenchServiceAuthentication workbenchAuthentication;

	@Autowired
	private SaTokenIdentityService identityService;

	@Autowired
	private LangService langService;

	@Autowired
	private KnowledgeTagConfig knowledgeTagConfig;

	@Autowired
	private PendingKnowledgeService pendingKnowledgeService;

	@Autowired(required = false)
	private DataAdapterQueryContexts adapterQueryContexts;

	@ManagementEndpoint(OntologyModelController.Operations.CHANGE)
	@PostMapping("/admin/editdatasetdesc")
	@ResponseBody
	public JSONObject editDataSetDesc(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			String strDataSetDesc = param.getString("datasetdesc").trim();
			if (strDataSetDesc !=null && !"".equals(strDataSetDesc)) {
				User user = SystemUtils.getCurUser();
				adminService.setDataSetDesc(strDataSetDesc, user);
			}
			ret.put("success", true);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
	@ManagementEndpoint(OntologyModelController.Operations.CHANGE)
	@PostMapping("/admin/editClassAttrTimeFormat")
    @ResponseBody
    public JSONObject editClassAttrTimeFormat(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			String className = param.getString("className").trim();
			String attr = param.getString("attr").trim();
			String format = param.getString("format").trim();
			if (!"".equals(className) && !"".equals(attr) && !"".equals(format)) {
				User user = SystemUtils.getCurUser();
				adminService.setClassAttrTimeFormat(className, attr, format, user);
			}
			ret.put("success", true);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
	@ManagementEndpoint(OntologyModelController.Operations.CHANGE)
	@PostMapping("/admin/addBucketIndicator")
    @ResponseBody
    public JSONObject addBucketIndicator(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			String className = param.getString("className").trim();
			String attrName = param.getString("attrName").trim();
			String indicatorName = param.getString("indicatorName").trim();
			String indicatorDesc = param.getString("indicatorDesc").trim();
			String indicatorUnit = param.getString("indicatorUnit").trim();
			if (!"".equals(className) && !"".equals(attrName) && !"".equals(indicatorName) && !"".equals(indicatorDesc) && !"".equals(indicatorUnit)) {
				User user = SystemUtils.getCurUser();
				adminService.addBucketIndicator(className, attrName, indicatorName, indicatorDesc, indicatorUnit, lang, user);
			}
			ret.put("success", true);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
	@ManagementEndpoint(OntologyModelController.Operations.CHANGE)
	@PostMapping("/admin/delBucketIndicator")
    @ResponseBody
    public JSONObject delBucketIndicator(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			String className = param.getString("className").trim();
			String attrName = param.getString("attrName").trim();
			String indicatorName = param.getString("indicatorName").trim();
			if (!"".equals(className) && !"".equals(attrName) && !"".equals(indicatorName)) {
				User user = SystemUtils.getCurUser();
				adminService.delBucketIndicator(className, attrName, indicatorName, user);
			}
			ret.put("success", true);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
	@ManagementEndpoint(OntologyModelController.Operations.CHANGE)
	@PostMapping("/admin/editBucketIndicatorDesc")
    @ResponseBody
    public JSONObject editBucketIndicatorDesc(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			String className = param.getString("className").trim();
			String attr = param.getString("attr").trim();
			String indicator = param.getString("indicator").trim();
			String desc = param.getString("desc").trim();
			if (!"".equals(className) && !"".equals(attr) && !"".equals(indicator) && !"".equals(desc)) {
				User user = SystemUtils.getCurUser();
				adminService.setBucketIndicatorDesc(className, attr, indicator, desc, user);
			}
			ret.put("success", true);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
	@ManagementEndpoint(OntologyModelController.Operations.CHANGE)
	@PostMapping("/admin/editBucketIndicatorUnit")
    @ResponseBody
    public JSONObject editBucketIndicatorUnit(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			String className = param.getString("className").trim();
			String attr = param.getString("attr").trim();
			String indicator = param.getString("indicator").trim();
			String unit = param.getString("unit").trim();
			if (!"".equals(className) && !"".equals(attr) && !"".equals(indicator)) {
				User user = SystemUtils.getCurUser();
				adminService.setBucketIndicatorUnit(className, attr, indicator, unit, user);
			}
			ret.put("success", true);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@ManagementEndpoint(OntologyModelController.Operations.READ)
	@PostMapping("/admin/getMetas")
    @ResponseBody
    public JSONObject getMetas(@RequestBody JSONObject param) {
		if (param.getBooleanValue("countOnly")) {
			User user = SystemUtils.getCurUser();
			return JSONObject.of("success", true, "data", adminService.countOntologyMetadata(user.getDomainId()));
		}
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			ret.put("success", true);
			var metadata = new JSONObject(adminService.getJSONRule(user.getDomainId()));
			var classes = metadata.getJSONArray("classDef");
			if (classes != null) {
				var labelledClasses = new JSONArray(classes.size());
				for (int i = 0; i < classes.size(); i++) {
					var definition = new JSONObject(classes.getJSONObject(i));
					definition.put("displayLabel", OntologyModelService.objectTypeLabel(
							definition.getString("className"), definition.getString("showName")));
					definition.put("primaryKeyField", DslUtil.getPrimaryKey(definition));
					labelledClasses.add(definition);
				}
				metadata.put("classDef", labelledClasses);
			}
			ret.put("data", metadata);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

    @Bean
    WorkbenchPanelRead ontologyMetadataCounts(ManagementRequestAccess management) {
        return new WorkbenchPanelRead("platform:OntologyType", "metadataCounts", (subject, parameters) -> {
            management.require(subject, OntologyModelController.Operations.READ);
            return adminService.countOntologyMetadata(subject.identity().domainId());
        });
    }

    OntologyModelPanelReads.ModelScopeFacts modelObjectTypeEndpoints(String domainId, Set<String> ids) {
        return new OntologyModelPanelReads.ModelScopeFacts(ids.isEmpty() ? List.of()
                : OntologyModelPanelReads.modelClasses(adminService.getJSONRule(domainId), ids::contains), List.of());
    }

	@ManagementEndpoint(OntologyModelController.Operations.READ)
	@PostMapping("/admin/getschemamarkdown")
	@ResponseBody
	public JSONObject getSchemaMarkdown(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			ret.put("success", true);
			ret.put("data", adminService.getSchemaMarkdown(param.getList("classNames", String.class), user.getDomainId()));
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@ManagementEndpoint(OntologyModelController.Operations.READ)
	@PostMapping("/admin/getschemamarkdown-v2")
	@ResponseBody
	public JSONObject getSchemaMarkdownV2(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			ret.put("success", true);
			ret.put("data", adminService.getSchemaMarkdownV2(param.getList("classNames", String.class), user.getDomainId()));
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@ManagementEndpoint(OntologyModelController.Operations.READ)
	@GetMapping("/admin/getDatasetDesc")
	@ResponseBody
	public JSONObject getDatasetDesc() {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			JSONObject rule = adminService.getPrettyJSONRule(user.getDomainId());
			ret.put("success", true);
			ret.put("data", rule.getString("datasetDesc"));
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@ManagementEndpoint(OntologyModelController.Operations.READ)
	@GetMapping("/admin/getAllClassNames")
	@ResponseBody
	public JSONObject getAllClassNames() {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			JSONObject rule = adminService.getPrettyJSONRule(user.getDomainId());
			List<String> classNames = new ArrayList<String>();
			JSONArray classDefs = rule.getJSONArray("classDefs");
			for (int i = 0; i < classDefs.size(); i++) {
				JSONObject classDef = classDefs.getJSONObject(i);
				classNames.add(classDef.getString("name"));
			}
			ret.put("success", true);
			ret.put("data", classNames);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@ManagementEndpoint(OntologyModelController.Operations.READ)
	@PostMapping("/admin/getSchemaByClassName")
	@ResponseBody
	public JSONObject getSchemaByClassName(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			List<String> classNames = param.getList("classNames", String.class);
			ret.put("success", true);
			ret.put("data", adminService.getSchemaByClassName(classNames, user.getDomainId()));
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@ManagementEndpoint(OntologyModelController.Operations.READ)
	@PostMapping("/admin/getRelationshipByClassNames")
	@ResponseBody
	public JSONObject getRelationshipByClassNames(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			List<String> classNames = param.getList("classNames", String.class);
			ret.put("success", true);
			ret.put("data", adminService.getRelationshipByClassNames(classNames, user.getDomainId()));
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
	@PostMapping("/admin/queryDistinctAttrValue")
	@ResponseBody
	public JSONObject queryDistinctAttrValue(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			UserDataPermission permission = identityService.getCurrentUserDataPermission();
			String className = param.getString("className");
			String attrName = param.getString("attrName");
			String like = param.getString("like");
			Integer limit = param.getInteger("limit");
			AdapterQueryContext queryContext = adapterQueryContexts == null ? null : adapterQueryContexts.fromUser(user, null);
			ret.put("success", true);
			ret.put("data", queryContext != null
					? adminService.queryDistinctAttrValue(className, attrName, like, limit == null ? 0 : limit, permission, user.getDomainId(), queryContext)
					: adminService.queryDistinctAttrValue(className, attrName, like, limit == null ? 0 : limit, permission, user.getDomainId()));
		} catch (DataAdapterUpstreamAuthException auth) {
			throw auth;
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}

	@ManagementEndpoint(Operations.KNOWLEDGE_CHANGE)
	@PostMapping("/admin/addBussinessKnowledge")
    @ResponseBody
    public JSONObject addBussinessKnowledge(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			String storedID = createKnowledge(lang, param);
			ret.put("success", true);
			// A create answers the entry it stored: a page that filled a draft of it records that object for the draft.
			ret.put("data", new JSONObject().fluentPut("id", storedID));
		} catch (OwnerRefusal e) {
			e.writeTo(ret);
		}
		return ret;
	}

	private String createKnowledge(String lang, JSONObject param) {
		// Fields the request leaves out take a new entry's defaults.
		JSONObject values = BussinessKnowledgeForm.values(null, param);
		String knowledgeID = values.getString("knowledgeID");
		String knowledgeTitle = values.getString("knowledgeTitle") == null ? "" : values.getString("knowledgeTitle").trim();
		String bk = values.getString("knowledgeText") == null ? "" : values.getString("knowledgeText").trim();
		int status = values.getInteger("status");
		List<String> listknowledgeTags = values.getList("knowledgeTags", String.class);
		BussinessKnowledgeForm.requireValidTitle(knowledgeTitle, lang, langService);
		// The content is what gets embedded and recalled; an entry without it is refused instead of reported as saved.
		if ("".equals(bk)) {
			throw new OwnerRefusal(SAVE_REFUSED, langService.get(lang, "Admin.knowledge.textRequired"));
		}
		User user = SystemUtils.getCurUser();
		return knowledgeService.addBussinessKnowledge(knowledgeID, knowledgeTitle, bk, status, listknowledgeTags, user);
	}
	
	@ManagementEndpoint(Operations.KNOWLEDGE_CHANGE)
	@PostMapping("/admin/editBussinessKnowledge")
    @ResponseBody
    public JSONObject editBussinessKnowledge(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			updateKnowledge(lang, param);
			ret.put("success", true);
		} catch (OwnerRefusal e) {
			e.writeTo(ret);
		}
		return ret;
	}

	private void updateKnowledge(String lang, JSONObject param) {
		String knowledgeID = param.getString("knowledgeID");
		// Without an ID there is nothing to edit; it is refused instead of reported as saved.
		if (knowledgeID == null || knowledgeID.isBlank()) {
			throw new OwnerRefusal(SAVE_REFUSED, langService.get(lang, "Admin.knowledge.idRequired"));
		}
		User user = SystemUtils.getCurUser();
		KnowledgeEntity current = knowledgeService.getBussinessKnowledge(user.getDomainId()).get(knowledgeID);
		if (current == null) {
			throw new OwnerRefusal(UNAVAILABLE, "Business knowledge not found in the current domain");
		}
		// Fields the request leaves out keep the entry's current values.
		JSONObject values = BussinessKnowledgeForm.values(current, param);
		String knowledgeTitle = values.getString("knowledgeTitle") == null ? "" : values.getString("knowledgeTitle").trim();
		String bk = values.getString("knowledgeText") == null ? "" : values.getString("knowledgeText").trim();
		int status = values.getInteger("status");
		List<String> listknowledgeTags = values.getList("knowledgeTags", String.class);
		BussinessKnowledgeForm.requireValidTitle(knowledgeTitle, lang, langService);
		if ("".equals(bk)) {
			throw new OwnerRefusal(SAVE_REFUSED, langService.get(lang, "Admin.knowledge.textRequired"));
		}
		knowledgeService.editBussinessKnowledge(knowledgeID, knowledgeTitle, bk, status, listknowledgeTags, user);
	}
	
	@ManagementEndpoint(Operations.KNOWLEDGE_CHANGE)
	@PostMapping(DELETE_PATH)
    @ResponseBody
    public JSONObject delBussinessKnowledge(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang, @RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			String knowledgeID = param.getString("knowledgeID");
			if (knowledgeID == null || knowledgeID.isBlank()) {
				throw new OwnerRefusal(DELETE_REFUSED, langService.get(lang, "Admin.knowledge.idRequired"));
			}
			User user = SystemUtils.getCurUser();
			knowledgeService.delBussinessKnowledge(knowledgeID, user);
			ret.put("success", true);
		} catch (OwnerRefusal e) {
			e.writeTo(ret);
		}
		return ret;
	}

    public static List<Declaration> businessKnowledgePanelOperations() {
        return BusinessKnowledgePanelOperations.declarations();
    }

    @ManagementEndpoint(Operations.KNOWLEDGE_CHANGE)
    @PostMapping(PATH + "/save")
    public ResponseEntity<JSONObject> savePanelKnowledge(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody SaveCall call) {
        if (call == null || call.target() == null)
            throw invalidInput("target");
        var values = submittedValues(call.input());
        var target = call.target();
        boolean draft = target.draft();
        String id = draft ? "" : target.selectedId();
        var locale = LocaleContextHolder.getLocale();
        String language = lang == null || lang.isBlank() ? locale.toLanguageTag() : lang;
        if (values.containsKey("knowledgeID") && !id.equals(values.get("knowledgeID"))) {
            return ResponseEntity.badRequest().body(PanelOperationCommonCopy.idMismatchRefusal(draft, locale));
        }
        try {
            if (draft) {
                return ResponseEntity.ok(ownerSuccess(JSONObject.of("id", createKnowledge(language, values))));
            }
            values.put("knowledgeID", id);
            updateKnowledge(language, values);
            return ResponseEntity.ok(ownerSuccess(JSONObject.of()));
        } catch (OwnerRefusal e) {
            return ResponseEntity.ok(ownerRefusal(e));
        }
    }

    @ManagementEndpoint(Operations.KNOWLEDGE_CHANGE)
    @PostMapping(PATH + "/approve")
    public ResponseEntity<JSONObject> approvePanelKnowledge(
            @RequestHeader(value = ControllerConst.LANG_HEADER_KEY, required = false) String lang,
            @RequestBody ApproveCall call) {
        if (call == null || call.target() == null)
            throw invalidInput("target");
        String id = call.target().selectedId();
        var locale = LocaleContextHolder.getLocale();
        String language = lang == null || lang.isBlank() ? locale.toLanguageTag() : lang;
        User user = SystemUtils.getCurUser();
        try {
            KnowledgeEntity entry = readKnowledgeEntries(user.getDomainId()).get(id);
            if (entry == null) {
                return ResponseEntity.ok(ownerRefusal(APPROVE_REFUSED, outsideDomain(locale, id)));
            }
            BusinessKnowledgePanelReads.requireCompleteTags(entry.getKnowledgeTags());
            String reason = approvalRefusal(locale, entry.getStatus());
            if (reason != null) {
                return ResponseEntity.ok(ownerRefusal(APPROVE_REFUSED, reason));
            }
            String knowledgeTitle = entry.getKnowledgeTitle() == null ? "" : entry.getKnowledgeTitle().trim();
            String knowledgeText = entry.getKnowledgeText() == null ? "" : entry.getKnowledgeText().trim();
            BussinessKnowledgeForm.requireValidTitle(knowledgeTitle, language, langService);
            if (knowledgeText.isEmpty()) {
                throw new OwnerRefusal(APPROVE_REFUSED, langService.get(language, "Admin.knowledge.textRequired"));
            }
            List<String> tags = entry.getKnowledgeTags() == null ? List.of() : entry.getKnowledgeTags();
            knowledgeService.editBussinessKnowledge(id, knowledgeTitle, knowledgeText, 1, tags, user);
            return ResponseEntity.ok(ownerSuccess(JSONObject.of()));
        } catch (OwnerRefusal e) {
            return ResponseEntity.ok(ownerRefusal(e));
        }
    }

    record PanelKnowledgeId(String id) {}

    @ManagementEndpoint(Operations.KNOWLEDGE_READ)
    @PostMapping(PATH + "/record")
    public JSONObject panelKnowledgeRecord(@RequestBody PanelKnowledgeId input) {
        if (input.id() == null || input.id().isEmpty())
            throw invalidInput("id");
        var snapshot = panelKnowledgeSnapshot();
        if (!snapshot.getBooleanValue("success")) return snapshot;
        var entry = snapshot.getJSONObject("data").getJSONObject(input.id());
        return entry == null ? refusal(UNAVAILABLE, outsideDomain(LocaleContextHolder.getLocale(), input.id()))
                : JSONObject.of("success", true, "data", JSONObject.of("label", entry.getString("knowledgeTitle")));
    }

    @ManagementEndpoint(Operations.KNOWLEDGE_READ)
    @PostMapping(PATH + "/inspect-delete")
    public JSONObject inspectPanelKnowledgeDelete(@RequestBody SelectedCalls calls) {
        var ids = calls.ids();
        var snapshot = panelKnowledgeSnapshot();
        if (!snapshot.getBooleanValue("success")) return snapshot;
        var entries = snapshot.getJSONObject("data");
        var locale = LocaleContextHolder.getLocale();
        var objects = new ArrayList<JSONObject>(ids.size());
        for (String id : ids) {
            var entry = entries.getJSONObject(id);
            if (entry == null) return refusal(UNAVAILABLE, outsideDomain(locale, id));
            objects.add(JSONObject.of("target", JSONObject.of("objectType", BussinessKnowledgeForm.OBJECT_TYPE, "primaryKey", id),
                    "label", entry.getString("knowledgeTitle")));
        }
        return JSONObject.of("success", true, "data", JSONObject.of("objects", objects, "total", ids.size(),
                "summary", text(locale, DELETE_IMPACT).replace("{count}", Integer.toString(ids.size()))));
    }

    private JSONObject panelKnowledgeSnapshot() {
        var snapshot = getBussinessKnowledge(new JSONObject());
        if (snapshot.getBooleanValue("success")) {
            for (Object value : snapshot.getJSONObject("data").values()) {
                var entry = (JSONObject) value;
                BusinessKnowledgePanelReads.requireCompleteTags(entry.getList("knowledgeTags", String.class));
            }
        }
        return snapshot;
    }
	
	@Bean
	WorkbenchPanelRead businessKnowledgePanelCount(ManagementRequestAccess management) {
		return new WorkbenchPanelRead(BussinessKnowledgeForm.OBJECT_TYPE, "count", (subject, parameters) -> {
			management.require(subject, Operations.KNOWLEDGE_READ);
			return Map.of("rows", List.of(), "total", knowledgeService.countBusinessKnowledge(subject.identity().domainId()));
		});
	}

    @Bean
    WorkbenchPanelRead businessKnowledgeInstanceDirectory(ManagementRequestAccess management) {
        return new WorkbenchPanelRead(BussinessKnowledgeForm.OBJECT_TYPE, "instanceDirectory", (subject, parameters) -> {
            management.require(subject, Operations.KNOWLEDGE_READ);
            var entries = new JSONObject();
            readKnowledgeEntries(subject.identity().domainId()).forEach((id, entry) -> entries.put(id,
                    JSONObject.of("knowledgeID", entry.getKnowledgeID(), "knowledgeTitle", entry.getKnowledgeTitle(),
                            "status", entry.getStatus())));
            return JSONObject.of("entries", entries);
        });
    }

    @Bean
    WorkbenchPanelRead businessKnowledgeInstanceRecord(ManagementRequestAccess management) {
        return new WorkbenchPanelRead(BussinessKnowledgeForm.OBJECT_TYPE, "instanceRecord", (subject, parameters) -> {
            management.require(subject, Operations.KNOWLEDGE_READ);
            String id = (String) parameters.get("primaryKey");
            var entry = readKnowledgeEntries(subject.identity().domainId()).get(id);
            if (entry == null) throw new OwnerRefusal("KNOWLEDGE_UNAVAILABLE", "Business knowledge " + id + " is not in this domain");
            return JSONObject.of("entry", JSONObject.of("knowledgeID", entry.getKnowledgeID(), "knowledgeTitle", entry.getKnowledgeTitle()));
        });
    }

    @Bean
    WorkbenchPanelRead businessKnowledgePanelQuery(ManagementRequestAccess management) {
        return new WorkbenchPanelRead(BussinessKnowledgeForm.OBJECT_TYPE, "query", (subject, parameters) -> {
            management.require(subject, Operations.KNOWLEDGE_READ);
            String domainId = subject.identity().domainId();
            String lang = LocaleContextHolder.getLocale().toLanguageTag();
            return BusinessKnowledgePanelReads.query(readKnowledgeEntries(domainId), pendingKnowledgeService.submissions(domainId),
                    (String) parameters.get("search"), (String) parameters.getOrDefault("status", "all"), lang, langService);
        });
    }

    @Bean
    WorkbenchPanelRead businessKnowledgePanelCounts(ManagementRequestAccess management) {
        return new WorkbenchPanelRead(BussinessKnowledgeForm.OBJECT_TYPE, "counts", (subject, parameters) -> {
            management.require(subject, Operations.KNOWLEDGE_READ);
            String lang = LocaleContextHolder.getLocale().toLanguageTag();
            return BusinessKnowledgePanelReads.counts(readKnowledgeEntries(subject.identity().domainId()).values(),
                    (String) parameters.get("search"), lang, langService);
        });
    }

    @Bean
    WorkbenchPanelRead businessKnowledgePanelRecord(ManagementRequestAccess management) {
        return new WorkbenchPanelRead(BussinessKnowledgeForm.OBJECT_TYPE, "record", (subject, parameters) -> {
            management.require(subject, Operations.KNOWLEDGE_READ);
            String id = (String) parameters.get("primaryKey");
            var entry = readKnowledgeEntries(subject.identity().domainId()).get(id);
            if (entry == null) throw new OwnerRefusal("KNOWLEDGE_UNAVAILABLE", "Business knowledge " + id + " is not in this domain");
            String lang = LocaleContextHolder.getLocale().toLanguageTag();
            return BusinessKnowledgePanelReads.record(entry, pendingKnowledgeService.submissions(subject.identity().domainId()).get(entry.getKnowledgeID()),
                    (String) parameters.get("search"), lang, langService);
        });
    }

    @Bean
    WorkbenchPanelRead businessKnowledgePanelApprovalRefusals(ManagementRequestAccess management) {
        return new WorkbenchPanelRead(BussinessKnowledgeForm.OBJECT_TYPE, REFUSAL_READ, (subject, parameters) -> {
            management.require(subject, Operations.KNOWLEDGE_READ);
            if (!APPROVE.equals(parameters.get("operation"))) {
                throw invalidInput("approvalInspection");
            }
            var statuses = knowledgeService.approvalStatuses(
                    subject.identity().domainId(), approvalIds(parameters.get("primaryKeys")));
            var locale = LocaleContextHolder.getLocale();
            return statuses.stream().map(status -> approvalRefusal(locale, status)).toList();
        });
    }

    private static List<String> approvalIds(Object value) {
        if (!(value instanceof List<?> ids) || ids.isEmpty()
                || ids.stream().anyMatch(id -> !(id instanceof String key) || key.isEmpty())) {
            throw invalidInput("approvalIds");
        }
        return ids.stream().map(String.class::cast).toList();
    }

    @Bean
    WorkbenchPanelRead businessKnowledgePanelForm(ManagementRequestAccess management) {
        return businessKnowledgeFormRead(management, false);
    }

    @Bean
    WorkbenchPanelRead businessKnowledgePanelCreateForm(ManagementRequestAccess management) {
        return businessKnowledgeFormRead(management, true);
    }

    private WorkbenchPanelRead businessKnowledgeFormRead(ManagementRequestAccess management, boolean draft) {
        return WorkbenchPanelRead.form(BussinessKnowledgeForm.OBJECT_TYPE, draft, (request, lang, subject) -> {
            management.require(subject, Operations.KNOWLEDGE_READ);
            JSONObject form = readKnowledgeForm(lang, subject.identity().domainId(), request);
            form.putIfAbsent("errors", List.of());
            return form;
        });
    }

    private Map<String, KnowledgeEntity> readKnowledgeEntries(String domainId) {
        return knowledgeService.getBussinessKnowledge(domainId);
    }

    /** Internal DataGov publication into OntoPlato's native Q&A knowledge index. */
    @PostMapping("/internal/platform/semantic-publications")
    @ResponseBody
    public JSONObject publishPlatformSemantics(jakarta.servlet.http.HttpServletRequest request,
            @RequestBody Map<String, Object> body) {
        workbenchAuthentication.authenticate(request);
        String domainId = stringValue(body.get("domain_id"));
        Integer projectId = numberValue(body.get("project_id"));
        if (domainId == null || domainId.isBlank() || projectId == null || projectId <= 0) {
            throw new org.springframework.web.server.ResponseStatusException(
                    org.springframework.http.HttpStatus.BAD_REQUEST, "domain_id and project_id are required");
        }
        String expectedDomain = request.getHeader("X-Ontoplato-Domain-Id");
        if (expectedDomain != null && !expectedDomain.isBlank() && !expectedDomain.equals(domainId)) {
            throw new org.springframework.web.server.ResponseStatusException(
                    org.springframework.http.HttpStatus.FORBIDDEN, "Platform domain does not match the request");
        }
        Object rawValue = body.get("assets");
        List<KnowledgeService.PlatformSemantic> assets = new ArrayList<>();
        if (rawValue != null) {
            if (!(rawValue instanceof List<?> raw)) {
                throw new org.springframework.web.server.ResponseStatusException(
                        org.springframework.http.HttpStatus.BAD_REQUEST, "assets must be an array");
            }
            for (Object value : raw) {
                if (!(value instanceof Map<?, ?> rawItem)) {
                    throw new org.springframework.web.server.ResponseStatusException(
                            org.springframework.http.HttpStatus.BAD_REQUEST, "Every semantic asset must be an object");
                }
                String id = stringValue(rawItem.get("id"));
                String type = stringValue(rawItem.get("type"));
                if (type == null) type = stringValue(rawItem.get("asset_type"));
                String title = stringValue(rawItem.get("name"));
                if (id == null || id.isBlank() || type == null || !Set.of("term", "rule").contains(type)
                        || title == null || title.isBlank()) {
                    throw new org.springframework.web.server.ResponseStatusException(
                            org.springframework.http.HttpStatus.BAD_REQUEST, "Semantic asset id, type and name are required");
                }
                StringBuilder text = new StringBuilder("【业务").append("term".equals(type) ? "术语" : "规则")
                        .append("】").append(title.trim());
                appendSemanticText(text, "定义", stringValue(rawItem.get("description")));
                Object aliasValue = rawItem.get("aliases");
                String aliases = aliasValue instanceof List<?> values
                        ? values.stream().map(AdminController::stringValue).filter(java.util.Objects::nonNull)
                                .filter(valueText -> !valueText.isBlank()).collect(java.util.stream.Collectors.joining("、"))
                        : null;
                appendSemanticText(text, "同义词", aliases);
                appendSemanticText(text, "计算口径", stringValue(rawItem.get("expression")));
                appendSemanticText(text, "条件", rawItem.get("conditions") == null ? null
                        : com.alibaba.fastjson2.JSON.toJSONString(rawItem.get("conditions")));
                assets.add(new KnowledgeService.PlatformSemantic(id, type, title.trim(), text.toString()));
            }
        }
        int count = knowledgeService.replacePlatformSemantics(domainId, projectId, assets);
        return JSONObject.of("success", true, "data", JSONObject.of("project_id", projectId,
                "domain_id", domainId, "published_count", count));
    }

    private static void appendSemanticText(StringBuilder text, String label, String value) {
        if (value != null && !value.isBlank()) text.append("\n").append(label).append("：").append(value.trim());
    }

    private static String stringValue(Object value) {
        return value == null ? null : String.valueOf(value);
    }

    private static Integer numberValue(Object value) {
        if (value instanceof Number number) return number.intValue();
        if (value instanceof String text) {
            try { return Integer.valueOf(text); }
            catch (NumberFormatException ignored) { return null; }
        }
        return null;
    }

    private JSONObject readKnowledgeForm(String lang, String domainId, Map<String, Object> request) {
        return BussinessKnowledgeForm.describe(lang, domainId, request, knowledgeService, langService, knowledgeTagConfig);
    }

    private static JSONObject knowledgeSearchFacts(KnowledgeEntity entry) {
        return JSONObject.of("knowledgeTitle", entry.getKnowledgeTitle(), "knowledgeText", entry.getKnowledgeText(),
                "knowledgeTags", entry.getKnowledgeTags(), "status", entry.getStatus());
    }

    private static JSONObject knowledgeEntryFacts(KnowledgeEntity entry, Map<String, JSONObject> submissions) {
        var facts = knowledgeSearchFacts(entry).fluentPut("knowledgeID", entry.getKnowledgeID());
        var submission = submissions.get(entry.getKnowledgeID());
        if (submission != null)
            facts.put("submission", JSONObject.of(
                    "sessionId", submission.getString("session_id"),
                    "runId", submission.getString("run_id"),
                    "quote", submission.getString("quote")));
        return facts;
    }
	@ManagementEndpoint(Operations.KNOWLEDGE_READ)
	@PostMapping("/admin/getBussinessKnowledge")
    @ResponseBody
    public JSONObject getBussinessKnowledge(@RequestBody JSONObject param) {
		if (param.getBooleanValue("countOnly")) {
			User user = SystemUtils.getCurUser();
			return JSONObject.of("success", true, "data",
					JSONObject.of("total", knowledgeService.countBusinessKnowledge(user.getDomainId())));
		}
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			Map<String, KnowledgeEntity> bussinessKnowledges = readKnowledgeEntries(user.getDomainId());
			var submissions = pendingKnowledgeService.submissions(user.getDomainId());
			var entries = new JSONObject();
			bussinessKnowledges.forEach((id, entry) -> entries.put(id, knowledgeEntryFacts(entry, submissions)));
			ret.put("success", true);
			ret.put("data", entries);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@ManagementEndpoint(Operations.KNOWLEDGE_READ)
	@PostMapping("/admin/bussinessKnowledge/form")
	@ResponseBody
	public JSONObject bussinessKnowledgeForm(@RequestHeader(ControllerConst.LANG_HEADER_KEY) String lang,
			@RequestBody Map<String, Object> param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			ret.put("success", true);
			ret.put("data", readKnowledgeForm(lang, user.getDomainId(), param));
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@ManagementEndpoint(Operations.KNOWLEDGE_READ)
	@PostMapping("/admin/getbussinessknowledgemarkdown")
	@ResponseBody
	public JSONObject getBussinessKnowledgeMarkdown(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			String bussinessKnowledgeMarkdown = adminService.getBussinessKnowledgeMarkdown(user.getDomainId());
			ret.put("success", true);
			ret.put("data", bussinessKnowledgeMarkdown);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	@ManagementEndpoint(OntologyModelController.Operations.READ)
	@GetMapping("/admin/getSchema")
	@ResponseBody
	public JSONObject getSchema() {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			JSONObject rule = adminService.getPrettyJSONRule(user.getDomainId());
			ret.put("success", true);
			ret.put("data", rule);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
	@ManagementEndpoint(OntologyModelController.Operations.CHANGE)
	@PostMapping("/admin/setSchema")
	@ResponseBody
	public JSONObject setSchema(@RequestBody JSONObject param) {
		JSONObject ret = new JSONObject();
		try {
			User user = SystemUtils.getCurUser();
			adminService.setPrettyJSONRule(param, user.getDomainId());
			ret.put("success", true);
		} catch (Exception e) {
			ret.put("success", false);
			ret.put("message", e.getMessage());
		}
		return ret;
	}
	
}
