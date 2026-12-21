package io.ontomato.dataengine.service.impl;

import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

import io.ontomato.dataengine.service.KnowledgeService;
import io.ontomato.dataengine.service.LangService;

import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DBSchemaUtil;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.context.annotation.Lazy;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Service;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.bean.AuditLog;
import io.ontomato.dataengine.bean.DslExecutionResult;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.AuditLogDao;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.dataAdapter.AdapterQueryContext;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.DataAdapterUpstreamAuthException;
import io.ontomato.dataengine.dataAdapter.DataSourceRouter;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.DataAdapterQueryContexts;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.service.OntologyModelService;
import io.ontomato.dataengine.service.OntologyRuleDraft;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.dataAdapter.DslExecutionMode;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import io.ontomato.dataengine.util.HttpRequestUtil;
import io.ontomato.dataengine.util.DslUtil;
import io.ontomato.dataengine.util.SystemUtils;

import cn.hutool.core.lang.UUID;

import static io.ontomato.dataengine.service.impl.OntologyModelServiceImpl.OPTION_KEY;

@Slf4j
@Service
public class AdminServiceImpl implements AdminService {

	@Autowired
    private DataRagConfig dataRagConfig;

	@Autowired
	private DataAdapterRegistry dataAdapterRegistry;
	
	@Autowired
	private BusinessConfigService businessConfigService;
	
	@Autowired
	private JSONRuleDao jsonRuleDao;

	@Autowired
	@Lazy
	private CoreAssetProductReferences productReferences;

	@Autowired
	private KnowledgeService knowledgeService;

	@Autowired
	private LangService langService;
	
	@Autowired
    private AuditLogDao auditLogDao;
	
	@Autowired
	private VectorResourceDao vectorResourceDao;

	@Autowired(required = false)
	private DataAdapterQueryContexts adapterQueryContexts;

	@Override
	public void setDataSetDesc(String dataSetDesc, User user) {
		if (dataSetDesc !=null && !"".equals(dataSetDesc)) {
			Map<String, Object> jsonRule = mutableJSONRule(user.getDomainId());
			jsonRule.put("datasetdesc", dataSetDesc);
			writeJSONRule(jsonRule, user.getDomainId());
			
			AuditLog auditLog = new AuditLog();
			auditLog.setId(UUID.randomUUID().toString());
	        auditLog.setBussiness(AuditLog.BUSSINESS_SCHEMA);
	        auditLog.setByAi(false);
	        auditLog.setUserId(user.getId());
	        auditLog.setUserName(user.getUserName());
	        auditLog.setOperation(AuditLog.OPERATION_UPD);
	        BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
	        String sysLang = businessConfig.getLang();
	        auditLog.setDescription(langService.get(sysLang, "AuditLog.datasetDesc.upd") + ": " + dataSetDesc);
	        auditLog.setParamter(dataSetDesc);
	        auditLog.setOperateTime(System.currentTimeMillis());
	        auditLogDao.save(auditLog, user.getDomainId());
		}
	}
	
	@Override
	public void setClassAttrTimeFormat(String className, String attr, String format, User user) {
		Map<String, Object> jsonRule = mutableJSONRule(user.getDomainId());
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		for (Map<String, Object> classDef : classDefs) {
			if (classDef.get("className").equals(className)) {
				List<Map<String, Object>> attrs = (List<Map<String, Object>>)classDef.get("attrs");
				for (Map<String, Object> attrDef : attrs) {
					if (attrDef.get("name").equals(attr)) {
						attrDef.put("format", format);
						writeJSONRule(jsonRule, user.getDomainId());
						
						AuditLog auditLog = new AuditLog();
						auditLog.setId(UUID.randomUUID().toString());
				        auditLog.setBussiness(AuditLog.BUSSINESS_SCHEMA);
				        auditLog.setByAi(false);
				        auditLog.setUserId(user.getId());
				        auditLog.setUserName(user.getUserName());
				        auditLog.setOperation(AuditLog.OPERATION_UPD);
				        BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
				        String sysLang = businessConfig.getLang();
				        auditLog.setDescription(langService.get(sysLang, "AuditLog.class") + ": " + className + ", " + langService.get(sysLang, "AuditLog.attr.upd") + ": " + attr);
				        auditLog.setParamter(JSONObject.toJSONString(attrDef));
				        auditLog.setOperateTime(System.currentTimeMillis());
				        auditLogDao.save(auditLog, user.getDomainId());
						break;
					}
				}
				break;
			}
		}
	}
	
	@Override
	public void addBucketIndicator(String className, String attrName, String indicatorName, String indicatorDesc, String indicatorUnit, String lang, User user) throws Exception {
		Map<String, Object> jsonRule = mutableJSONRule(user.getDomainId());
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		Map<String, Object> classDef = null;
		for (Map<String, Object> cd : classDefs) {
			if (cd.get("className").equals(className.trim())) {
				classDef = cd;
				break;
			}
		}
		if (classDef != null) {
			List<Map<String, Object>> attrs = (List<Map<String, Object>>)classDef.get("attrs");
			Map<String, Object> attrDef = null;
			for (Map<String, Object> ad : attrs) {
				if (ad.get("name").equals(attrName.trim())) {
					attrDef = ad;
					break;
				}
			}
			if (attrDef != null) {
				List<Map<String, Object>> indicators = (List<Map<String, Object>>)attrDef.get("indicators");
				boolean exist = false;
				for (Map<String, Object> indicator : indicators) {
					if (indicator.get("name").equals(indicatorName.trim())) {
						exist = true;
						break;
					}
				}
				if (!exist) {
					Map<String, Object> indicatorDef = new HashMap<String, Object>();
					indicatorDef.put("name", indicatorName.trim());
					indicatorDef.put("desc", indicatorDesc);
					indicatorDef.put("unit", indicatorUnit);
					indicators.add(indicatorDef);
					writeJSONRule(jsonRule, user.getDomainId());
					
					AuditLog auditLog = new AuditLog();
					auditLog.setId(UUID.randomUUID().toString());
			        auditLog.setBussiness(AuditLog.BUSSINESS_SCHEMA);
			        auditLog.setByAi(false);
			        auditLog.setUserId(user.getId());
			        auditLog.setUserName(user.getUserName());
			        auditLog.setOperation(AuditLog.OPERATION_UPD);
			        BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
			        String sysLang = businessConfig.getLang();
			        auditLog.setDescription(langService.get(sysLang, "AuditLog.class") + ": " + className + ", " + langService.get(sysLang, "AuditLog.attr") + ": " + attrName + ", " + langService.get(sysLang, "AuditLog.indicator.add") + ": " + indicatorName);
			        auditLog.setParamter(JSONObject.toJSONString(indicatorDef));
			        auditLog.setOperateTime(System.currentTimeMillis());
			        auditLogDao.save(auditLog, user.getDomainId());
				} else {
					throw new Exception(langService.get(lang, "Admin.indicator.exist"));
				}
			} else {
				throw new Exception(langService.get(lang, "Admin.attr.notFound"));
			}
		} else {
			throw new Exception(langService.get(lang, "Admin.class.notFound"));
		}
	}
	
	@Override
	public void delBucketIndicator(String className, String attrName, String indicatorName, User user) {
		Map<String, Object> jsonRule = mutableJSONRule(user.getDomainId());
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		Map<String, Object> classDef = null;
		for (Map<String, Object> cd : classDefs) {
			if (cd.get("className").equals(className)) {
				classDef = cd;
				break;
			}
		}
		if (classDef != null) {
			List<Map<String, Object>> attrs = (List<Map<String, Object>>)classDef.get("attrs");
			Map<String, Object> attrDef = null;
			for (Map<String, Object> ad : attrs) {
				if (ad.get("name").equals(attrName)) {
					attrDef = ad;
					break;
				}
			}
			if (attrDef != null) {
				List<Map<String, Object>> indicators = (List<Map<String, Object>>)attrDef.get("indicators");
				int removeIndex = -1;
				for (int i = 0; i < indicators.size(); i++) {
					Map<String, Object> indicator = indicators.get(i);
					if (indicator.get("name").equals(indicatorName)) {
						removeIndex = i;
						break;
					}
				}
				if (removeIndex >= 0) {
					indicators.remove(removeIndex);
					writeJSONRule(jsonRule, user.getDomainId());
					
					AuditLog auditLog = new AuditLog();
					auditLog.setId(UUID.randomUUID().toString());
			        auditLog.setBussiness(AuditLog.BUSSINESS_SCHEMA);
			        auditLog.setByAi(false);
			        auditLog.setUserId(user.getId());
			        auditLog.setUserName(user.getUserName());
			        auditLog.setOperation(AuditLog.OPERATION_UPD);
			        BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
			        String sysLang = businessConfig.getLang();
			        auditLog.setDescription(langService.get(sysLang, "AuditLog.class") + ": " + className + ", " + langService.get(sysLang, "AuditLog.attr") + ": " + attrName + ", " + langService.get(sysLang, "AuditLog.indicator.del") + ": " + indicatorName);
			        auditLog.setParamter(className + "    " + attrName + "    " + indicatorName);
			        auditLog.setOperateTime(System.currentTimeMillis());
			        auditLogDao.save(auditLog, user.getDomainId());
				}
			}
		}
	}
	
	@Override
	public void setBucketIndicatorDesc(String className, String attr, String indicator, String desc, User user) {
		Map<String, Object> jsonRule = mutableJSONRule(user.getDomainId());
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		for (Map<String, Object> classDef : classDefs) {
			if (classDef.get("className").equals(className)) {
				List<Map<String, Object>> attrs = (List<Map<String, Object>>)classDef.get("attrs");
				for (Map<String, Object> attrDef : attrs) {
					if (attrDef.get("name").equals(attr) && "bucket".equals(attrDef.get("type"))) {
						if (attrDef.get("indicators") != null) {
							List<Map<String, Object>> indicators = (List<Map<String, Object>>)attrDef.get("indicators");
							for (Map<String, Object> indicatorObj : indicators) {
								if (indicatorObj.get("name").equals(indicator)) {
									indicatorObj.put("desc", desc);
									writeJSONRule(jsonRule, user.getDomainId());
									
									AuditLog auditLog = new AuditLog();
									auditLog.setId(UUID.randomUUID().toString());
							        auditLog.setBussiness(AuditLog.BUSSINESS_SCHEMA);
							        auditLog.setByAi(false);
							        auditLog.setUserId(user.getId());
							        auditLog.setUserName(user.getUserName());
							        auditLog.setOperation(AuditLog.OPERATION_UPD);
							        BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
							        String sysLang = businessConfig.getLang();
							        auditLog.setDescription(langService.get(sysLang, "AuditLog.class") + ": " + className + ", " + langService.get(sysLang, "AuditLog.attr") + ": " + attr + ", " + langService.get(sysLang, "AuditLog.indicator.upd") + ": " + indicator);
							        auditLog.setParamter(JSONObject.toJSONString(indicatorObj));
							        auditLog.setOperateTime(System.currentTimeMillis());
							        auditLogDao.save(auditLog, user.getDomainId());
									break;
								}
							}
							break;
						}
					}
				}
				break;
			}
		}
	}
	
	@Override
	public void setBucketIndicatorUnit(String className, String attr, String indicator, String unit, User user) {
		Map<String, Object> jsonRule = mutableJSONRule(user.getDomainId());
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		for (Map<String, Object> classDef : classDefs) {
			if (classDef.get("className").equals(className)) {
				List<Map<String, Object>> attrs = (List<Map<String, Object>>)classDef.get("attrs");
				for (Map<String, Object> attrDef : attrs) {
					if (attrDef.get("name").equals(attr) && "bucket".equals(attrDef.get("type"))) {
						if (attrDef.get("indicators") != null) {
							List<Map<String, Object>> indicators = (List<Map<String, Object>>)attrDef.get("indicators");
							for (Map<String, Object> indicatorObj : indicators) {
								if (indicatorObj.get("name").equals(indicator)) {
									indicatorObj.put("unit", unit);
									writeJSONRule(jsonRule, user.getDomainId());
									
									AuditLog auditLog = new AuditLog();
									auditLog.setId(UUID.randomUUID().toString());
							        auditLog.setBussiness(AuditLog.BUSSINESS_SCHEMA);
							        auditLog.setByAi(false);
							        auditLog.setUserId(user.getId());
							        auditLog.setUserName(user.getUserName());
							        auditLog.setOperation(AuditLog.OPERATION_UPD);
							        BusinessConfig businessConfig = businessConfigService.get(user.getDomainId());
							        String sysLang = businessConfig.getLang();
							        auditLog.setDescription(langService.get(sysLang, "AuditLog.class") + ": " + className + ", " + langService.get(sysLang, "AuditLog.attr") + ": " + attr + ", " + langService.get(sysLang, "AuditLog.indicator.upd") + ": " + indicator);
							        auditLog.setParamter(JSONObject.toJSONString(indicatorObj));
							        auditLog.setOperateTime(System.currentTimeMillis());
							        auditLogDao.save(auditLog, user.getDomainId());
									break;
								}
							}
							break;
						}
					}
				}
				break;
			}
		}
	}

	@Override
	public void initializeOntologyRule(String domainId) {
		JSONObject rule;
		try {
			String content = new ClassPathResource("JSONRule.json").getContentAsString(StandardCharsets.UTF_8);
			rule = JSON.parseObject(content);
		} catch (IOException e) {
			throw new UncheckedIOException("Cannot read the initial ontology rule", e);
		}
		if (rule == null) throw new IllegalStateException("The initial ontology rule is empty");
		OntologyModelService.normalizeRuleAttributeTypes(rule, true);
		OntologyModelService.validateUniqueAttributeNames(rule, langService, LocaleContextHolder.getLocale().toLanguageTag());
		validatePrimaryKey(rule);
		validateOntologyInterfaces(rule, domainId);
		jsonRuleDao.initialize(rule, domainId);
	}

	@Override
	public Map<String, Object> getJSONRule(String domainId) {
		return requireInitializedRule(jsonRuleDao.query(domainId), domainId);
	}

	private Map<String, Object> mutableJSONRule(String domainId) {
		return OntologyRuleDraft.copyForUpdate(getJSONRule(domainId));
	}

	@Override
	public Map<String, Integer> countOntologyMetadata(String domainId) {
		return requireInitializedRule(jsonRuleDao.countMetadata(domainId), domainId);
	}

	@Override
	public Map<String, Integer> countModelMetadata(String domainId, List<String> classScope) {
		return requireInitializedRule(jsonRuleDao.countModelMetadata(domainId, classScope), domainId);
	}

	private static <T> Map<String, T> requireInitializedRule(Map<String, T> rule, String domainId) {
		if (rule == null) throw new IllegalStateException("Ontology rule is not initialized for domain " + domainId);
		return rule;
	}

	@Override
	public Map<String, String> getSchemaMarkdown(List<String> classNames, String domainId){
		Map<String, String> dbSchemaMarkdown = DBSchemaUtil.getDBSchema(getJSONRule(domainId), classNames);
		return dbSchemaMarkdown;
	}
	
	@Override
	public Map<String, String> getSchemaMarkdownV2(List<String> classNames, String domainId){
		Map<String, String> mapDBSchema =  new HashMap<String, String>();
		Map<String, Object> jsonRule = getJSONRule(domainId);
		String datasetDesc = (String)jsonRule.get("datasetdesc");
        mapDBSchema.put(DBSchemaUtil.KEY_DATASET_DESC, datasetDesc);
        String classNamesStr = DBSchemaUtil.generateClassNameMarkDown(jsonRule, classNames);
        mapDBSchema.put(DBSchemaUtil.KEY_CLASS_DEF, classNamesStr);
		return mapDBSchema;
	}
	
	@Override
	public String getSchemaByClassName(List<String> classNames, String domainId) {
		try {
			Map<String, Object> jsonRule = getJSONRule(domainId);
			String md = "";
			for (String className : classNames) {
				md += DBSchemaUtil.generateMarkDownByClassName(className, jsonRule) + "\n";
			}
			return md;
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			return "Failed to get object class attribute definitions";
		}
	}
	
	@Override
	public String getRelationshipByClassNames(List<String> classNames, String domainId) {
		try {
			Map<String, Object> jsonRule = getJSONRule(domainId);
			Map<String, Object> relationship_rule = (Map<String, Object>)jsonRule.get("relationship_rule");
			Set<String> classNameSet = new HashSet<String>();
			for (String className : classNames) {
				classNameSet.add(className.trim());
			}
			StringBuffer sbMarkDownRelationship = new StringBuffer();
	        sbMarkDownRelationship.append("| Source class | Relationship type | Target class | Relationship description |\n");
	        sbMarkDownRelationship.append("| ---------- | ---------- | ---------- | -------------------- |\n");
			for (String key : relationship_rule.keySet()) {
				Map<String, String> rel = (Map<String, String>)relationship_rule.get(key);
				if (classNameSet.contains(rel.get("fromclass")) || classNameSet.contains(rel.get("toclass"))) {
					sbMarkDownRelationship.append("| ").append(rel.get("fromclass"))
						.append(" | ").append(key)
	                    .append(" | ").append(rel.get("toclass"))
	                    .append(" | ").append(rel.get("desc"))
	                    .append(" |\n");
				}
			}
			return sbMarkDownRelationship.toString();
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			return "Failed to get relationship definitions";
		}
	}
	
	@Override
	public String queryDistinctAttrValue(String className, String attrName, String query, int limit, UserDataPermission permission, String domainId) {
		return queryDistinctAttrValue(className, attrName, query, limit, permission, domainId, null);
	}

	@Override
	public String queryDistinctAttrValue(String className, String attrName, String query, int limit,
			UserDataPermission permission, String domainId, AdapterQueryContext queryContext) {
		String md = "";
		int showRowDefault = 100;
		
		Map<String, Object> jsonRule = jsonRuleDao.query(domainId);
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		Map<String, Object> classDef = null;
		for (Map<String, Object> cd : classDefs) {
			if (cd.get("className").equals(className)) {
				classDef = cd;
				break;
			}
		}
		if (classDef != null) {
			List<Map<String, Object>> attrDefs = (List<Map<String, Object>>)classDef.get("attrs");
			Map<String, Object> attrDef = null;
			for (Map<String, Object> ad : attrDefs) {
				if (ad.get("name").equals(attrName)) {
					attrDef = ad;
					break;
				}
			}
			if (attrDef != null) {
				if ("varchar".equals(attrDef.get("type")) || "text".equals(attrDef.get("type"))) {
					JSONArray dsls = new JSONArray();
			        JSONObject dsl = new JSONObject();
			        dsl.put("problem", "");
			        JSONObject answer = new JSONObject();
			        JSONArray steps = new JSONArray();
			        JSONObject step0 = new JSONObject();
			        JSONObject graph0 = new JSONObject();
			        JSONArray patterns0 = new JSONArray();
			        JSONObject pattern0 = new JSONObject();
			        JSONArray objects0 = new JSONArray();
			        JSONObject object0 = new JSONObject();
			        object0.put("idx", 0);
			        object0.put("variable", "variable");
			        object0.put("class", className);
			        if (query != null && !"".equals(query.trim())) {
			        	query = query.trim();
			        	if (!query.startsWith("%") && !query.endsWith("%")) {
			        		query = "%" + query + "%";
			        	}
			        	JSONObject conditions = new JSONObject();
			        	JSONObject properties = new JSONObject();
			        	properties.put("field", attrName);
			        	properties.put("operator", "like");
			        	properties.put("value", query);
			        	conditions.put("properties", properties);
			        	object0.put("conditions", conditions);
			        }
			        objects0.add(object0);
			        pattern0.put("objects", objects0);
			        patterns0.add(pattern0);
			        graph0.put("patterns", patterns0);
			        graph0.put("pattern_logic", "and");
			        step0.put("graph", graph0);
			        JSONObject output0 = new JSONObject();
			        output0.put("to_user", true);
			        JSONArray fields0 = new JSONArray();
			        JSONObject field0 = new JSONObject();
					field0.put("variable", "variable");
					field0.put("field", attrName);
					field0.put("distinct", true);
					field0.put("as", attrName);
					fields0.add(field0);
			        output0.put("fields", fields0);
			        step0.put("output", output0);
			        steps.add(step0);
			        answer.put("steps", steps);
			        dsl.put("answer", answer);
			        dsls.add(dsl);
			        
			        List<String> values = new ArrayList<String>();
			        BusinessConfig businessConfig = businessConfigService.get(domainId);
			        AdapterQueryContext effectiveContext = resolveDistinctQueryContext(queryContext, domainId, businessConfig.getDataAdapter());
			        DslExecutionResult[] results = HttpRequestUtil.executeDsl(dataRagConfig, dataAdapterRegistry.create(businessConfig, jsonRule), JSON.toJSONString(dsls, Feature.WriteMapNullValue), null, false, jsonRule, vectorResourceDao, permission, DslExecutionMode.OPTIMIZED, domainId, effectiveContext);
			        rethrowUpstreamAuthFailure(results[1]);
			        Map<String, Object> rowPermissionDataMap = results[1].rawResponse();
			        if (rowPermissionDataMap.get("data") != null 
			        		&& ((List)rowPermissionDataMap.get("data")).size() > 0 
			        		&& ((Map)((List)rowPermissionDataMap.get("data")).get(0)).get("answer") != null
			        		&& ((List)((Map)((List)rowPermissionDataMap.get("data")).get(0)).get("answer")).size() > 0) {
			        	List<Map<String, Object>> rows = (List<Map<String, Object>>)((Map)((List)rowPermissionDataMap.get("data")).get(0)).get("answer");
			        	for (Map<String, Object> row : rows) {
			        		if (row.get(attrName) != null) {
			        			values.add(((String)row.get(attrName)).trim());
			        		}
			        	}
			        }
			        md = "There are " + values.size() + " deduplicated records matching the conditions\n";
			        int showRowSize = 0;
			        if (limit <= 0) {
			        	if (values.size() > showRowDefault) {
			        		md += "Only " + showRowDefault + " rows are shown here\n";
				        	showRowSize = showRowDefault;
			        	} else {
				        	showRowSize = values.size();
			        	}
			        } else if (limit > 0) {
			        	if (limit < values.size()) {
			        		md += "Only " + limit + " rows are shown here\n";
				        	showRowSize = limit;
			        	} else {
			        		showRowSize = values.size();
			        	}
			        }
			        md += "| Value |\n| --- |\n";
			        for (int i = 0; i < showRowSize; i++) {
			        	md += "| " + values.get(i) + " |\n";
			        }
				} else {
					md = "Object class `" + className + "`'s attribute `" + attrName + "` is not of varchar or text type";
				}
			} else {
				md = "Object class `" + className + "` does not contain attribute `" + attrName + "`";
			}
		} else {
			md = "Object class `" + className + "` does not exist";
		}
		
		return md;
	}

	private AdapterQueryContext resolveDistinctQueryContext(
			AdapterQueryContext explicit, String domainId, String adapterType) {
		if (explicit != null) {
			return DataAdapterQueryContexts.forDomainOrFallback(explicit, domainId, adapterType);
		}
		if (adapterQueryContexts != null) {
			try {
				User current = SystemUtils.getCurUser();
				if (current != null && domainId != null && domainId.equals(current.getDomainId())) {
					AdapterQueryContext resolved = adapterQueryContexts.fromUser(current, adapterType);
					if (resolved != null) {
						return resolved;
					}
				}
			} catch (RuntimeException ignored) {
				// Non-web or unit-test invocation without Spring/request context falls back below.
			}
		}
		return AdapterQueryContext.system(domainId, adapterType);
	}

	private static void rethrowUpstreamAuthFailure(DslExecutionResult result) {
		if (result == null || !result.failed()) {
			return;
		}
		for (Throwable current = result.failure().cause(); current != null; current = current.getCause()) {
			if (current instanceof DataAdapterUpstreamAuthException auth) {
				throw auth;
			}
		}
	}

	@Override
	public String getBussinessKnowledgeMarkdown(String domainId){
		StringBuffer sbMarkdown = new StringBuffer();
		String bussinessKnowledge = knowledgeService.getBussinessKnowledgeMarkdown(domainId);

		sbMarkdown.append(bussinessKnowledge).append("\n");
		return sbMarkdown.toString();
	}
	
	@Override
	public void writeJSONRule(Map<String, Object> jsonRule, String domainId) {
		OntologyModelService.normalizeRuleAttributeTypes(jsonRule, true);
		OntologyModelService.validateUniqueAttributeNames(jsonRule, langService, LocaleContextHolder.getLocale().toLanguageTag());
		validatePrimaryKey(jsonRule);
		validateOntologyInterfaces(jsonRule, domainId);
		jsonRuleDao.save(jsonRule, domainId);
	}

	@SuppressWarnings("unchecked")
	private void validateOntologyInterfaces(Map<String, Object> jsonRule, String domainId) {
		Map<String, Object> previousRule = jsonRuleDao.query(domainId);
		OntologyInterfaceRegistry.validate(jsonRule);
		validateInterfaceReferences(previousRule, jsonRule, domainId);
		if (OntologyInterfaceRegistry.definitions(jsonRule).isEmpty()) return;

		BusinessConfig businessConfig = businessConfigService.get(domainId);
		MultiDataSourceDefinition multi = businessConfig.getMultiDataSource();
		DataSourceRouter router = multi == null ? null : new DataSourceRouter(multi);

		for (Map<String, Object> definition : OntologyInterfaceRegistry.definitions(jsonRule)) {
			String interfaceName = Objects.toString(definition.get("name"), "");
			var implementations = OntologyInterfaceRegistry.implementations(jsonRule, interfaceName);
			if (implementations.isEmpty()) continue;
			String sourceId = null;
			for (Map<String, Object> implementation : implementations) {
				String className = Objects.toString(implementation.get("className"), "");
				String currentSource = multi == null
						? businessConfig.getDataAdapter()
						: router.sourceOfClass(className);
				if (currentSource == null || currentSource.isBlank()) {
					throw new IllegalArgumentException("Interface implementation class is not routed to a data source: "
							+ interfaceName + " <- " + className);
				}
				if (sourceId == null) {
					sourceId = currentSource;
				} else if (!sourceId.equals(currentSource)) {
					throw new IllegalArgumentException("All implementations of Interface [" + interfaceName
							+ "] must use one adapter source, but found [" + sourceId + "] and [" + currentSource + "]");
				}
				if (multi != null) {
					var source = multi.source(currentSource);
					if (source == null) {
						throw new IllegalArgumentException("Unknown Interface implementation source: " + currentSource);
					}
					if (!dataAdapterRegistry.provider(source.getAdapterType()).supportsInterfaceReads()) {
						throw new IllegalArgumentException("Data adapter [" + source.getAdapterType()
								+ "] does not support Interface reads for " + interfaceName);
					}
					validateInterfaceRelationshipMappings(jsonRule, definition, implementation, router, currentSource);
				}
			}
			if (multi == null && !dataAdapterRegistry.create(businessConfig, jsonRule).supportsInterfaceReads()) {
				throw new IllegalArgumentException("Data adapter [" + businessConfig.getDataAdapter()
						+ "] does not support Interface reads for " + interfaceName);
			}
		}
	}

	private void validateInterfaceReferences(
			Map<String, Object> previousRule,
			Map<String, Object> currentRule,
			String domainId) {
		if (previousRule == null || productReferences == null) return;
		Map<String, String> currentInterfaceShapes = new HashMap<>();
		for (Map<String, Object> definition : OntologyInterfaceRegistry.definitions(currentRule)) {
			String interfaceName = Objects.toString(definition.get("name"), null);
			if (interfaceName != null) {
				currentInterfaceShapes.put(interfaceName, OntologyInterfaceRegistry.contractHash(definition));
			}
		}
		for (Map<String, Object> definition : OntologyInterfaceRegistry.definitions(previousRule)) {
			String interfaceName = Objects.toString(definition.get("name"), null);
			String previousShape = OntologyInterfaceRegistry.contractHash(definition);
			String currentInterfaceShape = currentInterfaceShapes.get(interfaceName);
			if (interfaceName != null
					&& !Objects.equals(previousShape, currentInterfaceShape)
					&& productReferences.isReferenced(domainId, Asset.INTERFACE, interfaceName)) {
				throw new IllegalArgumentException(
						"Interface is referenced by a product and cannot be removed or changed: " + interfaceName);
			}
		}
	}

	@SuppressWarnings("unchecked")
	private void validateInterfaceRelationshipMappings(
			Map<String, Object> jsonRule,
			Map<String, Object> definition,
			Map<String, Object> implementation,
			DataSourceRouter router,
			String sourceId) {
		if (!(definition.get("relationships") instanceof List<?> contracts) || contracts.isEmpty()) {
			return;
		}
		Map<?, ?> mappings = implementation.get("relationships") instanceof Map<?, ?> values ? values : Map.of();
		Map<String, Object> concreteRelationships =
				jsonRule.get("relationship_rule") instanceof Map<?, ?> map ? (Map<String, Object>) map : Map.of();
		for (Object value : contracts) {
			Map<String, Object> contract = map(value);
			String name = Objects.toString(contract.get("name"), "");
			if (!(mappings.get(name) instanceof Map<?, ?> mapping)) {
				if (Boolean.TRUE.equals(contract.get("required"))) {
					throw new IllegalArgumentException("Required Interface relationship is not mapped: "
							+ definition.get("name") + "." + name + " <- " + implementation.get("className"));
				}
				continue;
			}
			String relation = Objects.toString(mapping.get("relation"), "");
			String targetClass = Objects.toString(mapping.get("targetClass"), "");
			Object raw = concreteRelationships.get(relation);
			if (!(raw instanceof Map<?, ?> relationMap)) {
				throw new IllegalArgumentException("Unknown concrete relationship in Interface mapping: " + relation);
			}
			Map<String, Object> relationDef = map(relationMap);
			boolean incoming = OntologyInterfaceRegistry.relationshipIncoming(contract);
			String implementationClass = Objects.toString(implementation.get("className"), "");
			String expectedFromClass = incoming ? targetClass : implementationClass;
			String expectedToClass = incoming ? implementationClass : targetClass;
			if (!Objects.equals(expectedFromClass, relationDef.get("fromclass"))
					|| !Objects.equals(expectedToClass, relationDef.get("toclass"))) {
				throw new IllegalArgumentException("Interface relationship mapping does not match its concrete relationship: " + relation);
			}
			String targetSource = router.sourceOfClass(targetClass);
			if (!Objects.equals(sourceId, targetSource)) {
				throw new IllegalArgumentException("Interface relationship crosses adapter sources: " + relation);
			}
		}
	}

	@SuppressWarnings("unchecked")
	private static Map<String, Object> map(Object value) {
		return (Map<String, Object>) value;
	}

	/** Classes may use the implicit key. A declared key must be unique, enabled and varchar. */
	private void validatePrimaryKey(Map<String, Object> jsonRule) {
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>) jsonRule.get("classDef");
		for (Map<String, Object> classDef : classDefs) {
			String className = (String) classDef.get("className");
			List<Map<String, Object>> attrs = (List<Map<String, Object>>) classDef.get("attrs");
			var declaredKeys = attrs.stream().filter(DslUtil::isDeclaredPrimaryKey).toList();
			if (declaredKeys.size() > 1) {
				throw new IllegalArgumentException("Class [" + className
						+ "] may have at most one attribute marked primaryKey=true, but found " + declaredKeys.size());
			}
			for (var key : declaredKeys) {
				String name = (String) key.get("name");
				if (Boolean.FALSE.equals(key.get("enable"))) {
					throw new IllegalArgumentException("Primary key [" + name + "] of class [" + className + "] must be enabled (enable=false)");
				}
				if (!"varchar".equals(key.get("type"))) {
					throw new IllegalArgumentException("Primary key [" + name + "] of class [" + className
							+ "] must be of type varchar, but was " + key.get("type"));
				}
			}
		}
	}

	@Override
	public JSONObject getPrettyJSONRule(String domainId) {
		Map<String, Object> jsonRule = getJSONRule(domainId);
		JSONObject json = new JSONObject();
		json.put("datasetDesc", jsonRule.get("datasetdesc"));
		json.put("classList", jsonRule.get("classlist"));
		json.put(OntologyInterfaceRegistry.INTERFACE_LIST, jsonRule.get(OntologyInterfaceRegistry.INTERFACE_LIST));
		JSONArray classDefs = new JSONArray();
		if (jsonRule.get("classDef") != null) {
			for (Map<String, Object> classDef : (List<Map<String, Object>>)jsonRule.get("classDef")) {
				JSONObject classDefJson = new JSONObject();
				classDefJson.put("name", classDef.get("className"));
				classDefJson.put("showName", classDef.get("showName"));
				classDefJson.put("desc", classDef.get("classDesc"));
				classDefJson.put("classToCard", classDef.get("classToCard"));
				classDefJson.put("instanceToCard", classDef.get("instanceToCard"));
				JSONArray attrDefs = new JSONArray();
				if (classDef.get("attrs") != null) {
					for (Map<String, Object> attrDef : (List<Map<String, Object>>)classDef.get("attrs")) {
						JSONObject attrDefJson = new JSONObject();
						attrDefJson.put("name", attrDef.get("name"));
						attrDefJson.put("showName", attrDef.get("showName"));
						attrDefJson.put("desc", attrDef.get("attrDesc"));
						attrDefJson.put("type", attrDef.get("type"));
						attrDefJson.put("bizzKey", attrDef.get("bizzkey"));
						attrDefJson.put("enable", attrDef.get("enable"));
						attrDefJson.put("primaryKey", attrDef.get("primaryKey"));
						if (attrDef.get(OPTION_KEY) instanceof List<?> options && !options.isEmpty()) {
							attrDefJson.put(OPTION_KEY, options);
						}
						if (attrDef.get("indicators") != null) {
							JSONArray indicatorDefs = new JSONArray();
							for (Map<String, Object> indicatorDef : (List<Map<String, Object>>)attrDef.get("indicators")) {
								JSONObject indicatorDefJson = new JSONObject();
								indicatorDefJson.put("name", indicatorDef.get("name"));
								indicatorDefJson.put("desc", indicatorDef.get("desc"));
								indicatorDefJson.put("unit", indicatorDef.get("unit"));
								indicatorDefs.add(indicatorDefJson);
							}
							attrDefJson.put("indicators", indicatorDefs);
						}
						attrDefs.add(attrDefJson);
					}
				}
				classDefJson.put("attrs", attrDefs);
				classDefs.add(classDefJson);
			}
		}
		json.put("classDefs", classDefs);
		JSONObject relationshipDefs = new JSONObject();
		if (jsonRule.get("relationship_rule") != null) {
			for (String key : ((Map<String, Object>)jsonRule.get("relationship_rule")).keySet()) {
				Map<String, Object> relationshipDef = (Map<String, Object>)((Map<String, Object>)jsonRule.get("relationship_rule")).get(key);
				JSONObject relationshipDefJson = new JSONObject();
				relationshipDefJson.put("fromClass", relationshipDef.get("fromclass"));
				relationshipDefJson.put("toClass", relationshipDef.get("toclass"));
				relationshipDefJson.put("desc", relationshipDef.get("desc"));
				relationshipDefJson.put("fromField", relationshipDef.get("fromField"));
				relationshipDefJson.put("toField", relationshipDef.get("toField"));
				for (String field : List.of("type", "linkTable", "linkTableFromField", "linkTableToField")) {
					if (relationshipDef.get(field) != null) {
						relationshipDefJson.put(field, relationshipDef.get(field));
					}
				}
				relationshipDefs.put(key, relationshipDefJson);
			}
		}
		json.put("relationshipDefs", relationshipDefs);
		json.put(OntologyInterfaceRegistry.INTERFACE_DEFS,
				jsonRule.getOrDefault(OntologyInterfaceRegistry.INTERFACE_DEFS, List.of()));
		json.put(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS,
				jsonRule.getOrDefault(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS, List.of()));
		return json;
	}
	
	@Override
	public void setPrettyJSONRule(JSONObject prettyJsonRule, String domainId) {
		Map<String, Object> prettyRule = JSON.parseObject(prettyJsonRule.toString());
		Map<String, Object> rule = new HashMap<String, Object>();
		rule.put("datasetdesc", prettyRule.get("datasetDesc"));
		rule.put("classlist", prettyRule.get("classList"));
		rule.put(OntologyInterfaceRegistry.INTERFACE_LIST,
				prettyRule.getOrDefault(OntologyInterfaceRegistry.INTERFACE_LIST, List.of()));
		List<Map<String, Object>> classDefs = new ArrayList<Map<String, Object>>();
		if (prettyRule.get("classDefs") != null) {
			for (Map<String, Object> cd : (List<Map<String, Object>>)prettyRule.get("classDefs")) {
				Map<String, Object> classDef = new HashMap<String, Object>();
				classDef.put("className", cd.get("name"));
				classDef.put("showName", cd.get("showName"));
				classDef.put("classDesc", cd.get("desc"));
				classDef.put("classToCard", cd.get("classToCard"));
				classDef.put("instanceToCard", cd.get("instanceToCard"));
				List<Map<String, Object>> attrDefs = new ArrayList<Map<String, Object>>();
				if (cd.get("attrs") != null) {
					for (Map<String, Object> ad : (List<Map<String, Object>>)cd.get("attrs")) {
						Map<String, Object> attrDef = new HashMap<String, Object>();
						attrDef.put("name", ad.get("name"));
						attrDef.put("showName", ad.get("showName"));
						attrDef.put("attrDesc", ad.get("desc"));
						attrDef.put("type", ad.get("type"));
						attrDef.put("bizzkey", ad.get("bizzKey"));
						attrDef.put("enable", ad.get("enable"));
						attrDef.put("primaryKey", ad.get("primaryKey"));
						if (ad.containsKey(OPTION_KEY)) {
							OntologyModelServiceImpl.importAttributeOptions((String) cd.get("name"), attrDef, ad.get(OPTION_KEY));
						}
						if (ad.get("indicators") != null) {
							List<Map<String, Object>> indicatorDefs = new ArrayList<Map<String, Object>>();
							for (Map<String, Object> id : (List<Map<String, Object>>)ad.get("indicators")) {
								Map<String, Object> indicatorDef = new HashMap<String, Object>();
								indicatorDef.put("name", id.get("name"));
								indicatorDef.put("desc", id.get("desc"));
								indicatorDef.put("unit", id.get("unit"));
								indicatorDefs.add(indicatorDef);
							}
							attrDef.put("indicators", indicatorDefs);
						}
						attrDefs.add(attrDef);
					}
				}
				classDef.put("attrs", attrDefs);
				classDefs.add(classDef);
			}
		}
		rule.put("classDef", classDefs);
		Map<String, Map<String, String>> relationshipDefs = new HashMap<String, Map<String, String>>();
		if (prettyRule.get("relationshipDefs") != null) {
			for (String key : ((Map<String, Map<String, String>>)prettyRule.get("relationshipDefs")).keySet()) {
				Map<String, String> rd = ((Map<String, Map<String, String>>)prettyRule.get("relationshipDefs")).get(key);
				Map<String, String> relationshipDef = new HashMap<String, String>();
				relationshipDef.put("fromclass", rd.get("fromClass"));
				relationshipDef.put("toclass", rd.get("toClass"));
				relationshipDef.put("desc", rd.get("desc"));
				relationshipDef.put("fromField", rd.get("fromField"));
				relationshipDef.put("toField", rd.get("toField"));
				for (String field : List.of("type", "linkTable", "linkTableFromField", "linkTableToField")) {
					if (rd.get(field) != null) {
						relationshipDef.put(field, rd.get(field));
					}
				}
				relationshipDef.put("fromdesc", "");
				relationshipDef.put("todesc", "");
				relationshipDefs.put(key, relationshipDef);
			}
		}
		rule.put("relationship_rule", relationshipDefs);
		rule.put(OntologyInterfaceRegistry.INTERFACE_DEFS,
				JSON.parseObject(JSON.toJSONString(
						prettyRule.getOrDefault(OntologyInterfaceRegistry.INTERFACE_DEFS, List.of())),
						List.class));
		rule.put(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS,
				JSON.parseObject(JSON.toJSONString(
						prettyRule.getOrDefault(OntologyInterfaceRegistry.INTERFACE_IMPLEMENTATIONS, List.of())),
						List.class));
		writeJSONRule(rule, domainId);
	}

}
