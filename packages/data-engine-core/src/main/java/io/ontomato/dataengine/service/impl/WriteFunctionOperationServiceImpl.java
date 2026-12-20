package io.ontomato.dataengine.service.impl;

import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.io.InputStream;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.stereotype.Service;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.bean.VectorResource;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.service.BusinessConfigService;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.WriteFunctionOperationService;
import io.ontomato.dataengine.util.DslUtil;

import lombok.extern.slf4j.Slf4j;

@Slf4j
@Service
public class WriteFunctionOperationServiceImpl implements WriteFunctionOperationService {
	
	@Autowired
	private DataRagConfig dataRagConfig;

	@Autowired
	private DataAdapterRegistry dataAdapterRegistry;
	
	@Autowired
	private BusinessConfigService businessConfigService;

	@Autowired
	private LangService langService;
	
	@Autowired
	private JSONRuleDao jsonRuleDao;
	
	@Autowired
	private VectorResourceDao vectorResourceDao;

	@Autowired
	private io.ontomato.dataengine.service.DataSandboxService dataSandboxes;
	
	@Override
	public void insert(String className, JSONArray objs, String sandboxId, String domainId) throws Exception {
		Map<String, Object> classDef = getClassDefByClassName(className, domainId);
		if (classDef != null) {
			validateInsertObjects(classDef, objs);
			DataAdapter adapter = getDataAdapter(domainId, sandboxId);
			adapter.insertObjects(sandboxId, classDef, objs);
		} else {
			throw new Exception(langService.get(businessConfigService.get(domainId).getLang(), "WriteFunctionOperation.classNotExist") + "[" + className + "]");
		}
	}

	@Override
	public int batchUpsert(String className, JSONArray objs, String sandboxId, String domainId) throws Exception {
		Map<String, Object> classDef = getClassDefByClassName(className, domainId);
		if (classDef == null) throw new Exception("Unknown class: [" + className + "]");
		if (objs == null || objs.isEmpty()) throw new IllegalArgumentException("objs: expected a nonempty array of object dictionaries");
		String pk = primaryKeyAttribute(classDef);
		if (pk != null) {
			for (int i = 0; i < objs.size(); i++) {
				JSONObject obj = objs.getJSONObject(i);
				Object current = obj.get(pk);
				if ((current == null || String.valueOf(current).isBlank()) && obj.get("object_id") != null) {
					obj.put(pk, obj.get("object_id"));
				}
			}
		}
		DataAdapter adapter = getDataAdapter(domainId, sandboxId);
		return adapter.batchUpsertObjects(sandboxId, classDef, objs);
	}

	private String primaryKeyAttribute(Map<String, Object> classDef) {
		Object attrs = classDef.get("attrs");
		if (!(attrs instanceof List<?> list)) return null;
		for (Object item : list) {
			if (!(item instanceof Map<?, ?> attr)) continue;
			if (Boolean.TRUE.equals(attr.get("primaryKey"))) return (String) attr.get("name");
		}
		return null;
	}

	@Override
	public int batchDelete(String className, JSONArray primaryKeys, String sandboxId, String domainId) throws Exception {
		Map<String, Object> classDef = getClassDefByClassName(className, domainId);
		if (classDef == null) throw new Exception("Unknown class: [" + className + "]");
		if (primaryKeys == null || primaryKeys.isEmpty()) throw new IllegalArgumentException("primaryKeys: expected a nonempty array");
		DataAdapter adapter = getDataAdapter(domainId, sandboxId);
		return adapter.batchDeleteObjects(sandboxId, classDef, primaryKeys);
	}

	@Override
	public int upsertRelations(JSONArray edges, String sandboxId, String domainId) throws Exception {
		if (edges == null || edges.isEmpty()) throw new IllegalArgumentException("edges: expected a nonempty array");
		// Relationship writes resolve classDefs/relationship_rule from the domain rule; unlike object writes,
		// a null-rule adapter would NPE in createEdge.
		DataAdapter adapter = getDataAdapter(domainId, jsonRuleDao.adapterView(domainId), sandboxId);
		return adapter.upsertRelations(sandboxId, edges);
	}

	@Override
	public JSONObject materializeSyncTarget(JSONArray classNames, JSONArray edgeTypes, String sandboxId, String domainId)
			throws Exception {
		Map<String, Object> jsonRule = jsonRuleDao.adapterView(domainId);
		List<Map<String, Object>> all = (List<Map<String, Object>>) jsonRule.get("classDef");
		List<Map<String, Object>> selected = new ArrayList<Map<String, Object>>();
		if (classNames == null || classNames.isEmpty()) throw new IllegalArgumentException("classNames: expected a nonempty array");
		for (int i = 0; i < classNames.size(); i++) {
			String name = classNames.getString(i);
			Map<String, Object> found = null;
			if (all != null) for (Map<String, Object> cd : all) if (name.equals(cd.get("className"))) { found = cd; break; }
			if (found == null) throw new Exception("Unknown class: [" + name + "]");
			selected.add(found);
		}
		List<String> edges = new ArrayList<String>();
		if (edgeTypes != null) for (int i = 0; i < edgeTypes.size(); i++) edges.add(edgeTypes.getString(i));
		DataAdapter adapter = getDataAdapter(domainId, sandboxId);
		return adapter.materializeSyncTarget(sandboxId, selected, edges);
	}
	
	private Map<String, Object> getClassDefByClassName(String className, String domainId) {
		Map<String, Object> jsonRule = jsonRuleDao.adapterView(domainId);
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		Map<String, Object> classDef = null;
		for (Map<String, Object> cd : classDefs) {
			if (cd.get("className").equals(className)) {
				classDef = cd;
				break;
			}
		}
		return classDef;
	}

	/** Collect the names of all enabled vector-type attributes of a class. */
	private Set<String> collectVectorAttrs(Map<String, Object> classDef) {
		Set<String> vectorAttrs = new HashSet<String>();
		if (classDef != null && classDef.get("attrs") != null) {
			List<Map<String, Object>> attrDefs = (List<Map<String, Object>>) classDef.get("attrs");
			for (Map<String, Object> attrDef : attrDefs) {
				if (attrDef.get("enable") == null || (Boolean) attrDef.get("enable")) {
					if ("vector".equals(attrDef.get("type"))) {
						vectorAttrs.add((String) attrDef.get("name"));
					}
				}
			}
		}
		return vectorAttrs;
	}

    /** Validate the complete external batch before creating an adapter or writing any row. */
    private void validateInsertObjects(Map<String, Object> classDef, JSONArray objs) {
        if (objs == null || objs.isEmpty())
            throw new IllegalArgumentException("objs: expected a nonempty array of object dictionaries");
        Set<String> vectorAttrs = collectVectorAttrs(classDef);
        for (int i = 0; i < objs.size(); i++) {
            if (!(objs.get(i) instanceof Map<?, ?> obj) || obj.isEmpty())
                throw new IllegalArgumentException("objs[" + i + "]: expected a nonempty object dictionary");
            for (String field : vectorAttrs)
                if (obj.containsKey(field))
                    throw new IllegalArgumentException("objs[" + i + "]." + field + ": vector attributes cannot be inserted; use appendVector");
        }
    }

	/** update rejects any vector attribute in setValues (use updateVector/appendVector instead). */
	private void rejectVectorAttrs(Map<String, Object> classDef, JSONObject setValues, String domainId) throws Exception {
		Set<String> vectorAttrs = collectVectorAttrs(classDef);
		if (vectorAttrs.isEmpty() || setValues == null) {
			return;
		}
		for (String va : vectorAttrs) {
			if (setValues.containsKey(va)) {
				throw new Exception(langService.get(businessConfigService.get(domainId).getLang(), "WriteFunctionOperation.vectorAttrNotAllowed") + "[" + va + "]");
			}
		}
	}

	/** Before deleting objects, remove their vector table records and files. */
	private void cleanupVectorAttrs(DataAdapter adapter, Map<String, Object> classDef, String className, JSONObject where, String sandboxId, String domainId) throws Exception {
		Set<String> vectorAttrs = collectVectorAttrs(classDef);
		if (vectorAttrs.isEmpty()) {
			return;
		}
		List<String> objectIds = queryObjectIds(adapter, className, classDef, where, sandboxId, domainId);
		if (objectIds.isEmpty()) {
			return;
		}
		boolean sandbox = inSandbox(sandboxId);
		String prefixClassName = sandbox ? adapter.sandboxClassName(sandboxId, className) : className;
		for (String objectId : objectIds) {
			for (String va : vectorAttrs) {
				if (sandbox) {
					vectorResourceDao.deleteByObjectId(prefixClassName, va,
						adapter.sandboxObjectId(sandboxId, className, objectId),
						domainId, adapter.sandboxVectorTable(prefixClassName, va));
				} else {
					vectorResourceDao.deleteByObjectId(prefixClassName, va, objectId, domainId);
				}
			}
		}
	}

	/** Query the primary-key values of the objects matching the where condition. */
	private List<String> queryObjectIds(DataAdapter adapter, String className, Map<String, Object> classDef, JSONObject where, String sandboxId, String domainId) throws Exception {
		String pk = DslUtil.getPrimaryKey(classDef);

		JSONObject object = new JSONObject();
		object.put("idx", 0);
		object.put("variable", "c");
		object.put("class", className);
		if (where != null && !where.isEmpty()) {
			JSONObject conditions = new JSONObject();
			conditions.put("properties", where);
			object.put("conditions", conditions);
		}

		JSONArray objects = new JSONArray();
		objects.add(object);
		JSONObject pattern = new JSONObject();
		pattern.put("objects", objects);
		JSONArray patterns = new JSONArray();
		patterns.add(pattern);
		JSONObject graph = new JSONObject();
		graph.put("patterns", patterns);
		graph.put("pattern_logic", "and");

		JSONObject field = new JSONObject();
		field.put("as", "pk");
		field.put("variable", "c");
		field.put("field", pk);
		JSONArray fields = new JSONArray();
		fields.add(field);
		JSONObject output = new JSONObject();
		output.put("to_user", true);
		output.put("fields", fields);

		JSONObject step = new JSONObject();
		step.put("graph", graph);
		step.put("output", output);
		JSONArray steps = new JSONArray();
		steps.add(step);
		JSONObject answer = new JSONObject();
		answer.put("steps", steps);
		JSONObject dsl = new JSONObject();
		dsl.put("answer", answer);

		Map<String, Object> result = adapter.query(dsl, sandboxId, domainId, vectorResourceDao, dataRagConfig);
		List<String> ids = new ArrayList<String>();
		Object dataObj = result == null ? null : result.get("data");
		JSONArray dataArr = null;
		if (dataObj instanceof JSONArray) {
			dataArr = (JSONArray) dataObj;
		} else if (dataObj instanceof List) {
			dataArr = new JSONArray((List<?>) dataObj);
		}
		if (dataArr != null && !dataArr.isEmpty()) {
			JSONObject first = dataArr.getJSONObject(0);
			JSONArray rows = first == null ? null : first.getJSONArray("answer");
			if (rows != null) {
				for (int i = 0; i < rows.size(); i++) {
					JSONObject row = rows.getJSONObject(i);
					Object pkVal = row == null ? null : row.get("pk");
					if (pkVal != null) {
						ids.add(String.valueOf(pkVal));
					}
				}
			}
		}
		return ids;
	}

	@Override
	public void update(String className, JSONObject setValues, JSONObject where, String sandboxId, String domainId) throws Exception {
		Map<String, Object> classDef = getClassDefByClassName(className, domainId);
		if (classDef != null) {
			rejectVectorAttrs(classDef, setValues, domainId);
			DataAdapter adapter = getDataAdapter(domainId, sandboxId);
			adapter.updateObjects(sandboxId, classDef, setValues, where);
		} else {
			throw new Exception(langService.get(businessConfigService.get(domainId).getLang(), "WriteFunctionOperation.classNotExist") + "[" + className + "]");
		}
	}

	@Override
	public void delete(String className, JSONObject where, String sandboxId, String domainId) throws Exception {
		Map<String, Object> classDef = getClassDefByClassName(className, domainId);
		if (classDef != null) {
			Map<String, Object> jsonRule = jsonRuleDao.adapterView(domainId);
			DataAdapter adapter = getDataAdapter(domainId, jsonRule, sandboxId);
			cleanupVectorAttrs(adapter, classDef, className, where, sandboxId, domainId);
			adapter.deleteObjects(sandboxId, classDef, where);
		} else {
			throw new Exception(langService.get(businessConfigService.get(domainId).getLang(), "WriteFunctionOperation.classNotExist") + "[" + className + "]");
		}
	}

	@Override
	public void createEdge(String relationName, String sourceClassName, String sourceObjId, String targetClassName, String targetObjId, String sandboxId, String domainId) throws Exception {
		Map<String, Object> jsonRule = jsonRuleDao.adapterView(domainId);
		Map<String, Object> relationship_rule = (Map<String, Object>)jsonRule.get("relationship_rule");
		if (relationship_rule.get(relationName) != null) {
			DataAdapter adapter = getDataAdapter(domainId, jsonRule, sandboxId);
			adapter.createEdge(sandboxId, relationName, sourceClassName, sourceObjId, targetClassName, targetObjId);
		} else {
			throw new Exception(langService.get(businessConfigService.get(domainId).getLang(), "WriteFunctionOperation.relationNotExist") + "[" + relationName + "]");
		}
	}

	@Override
	public void deleteEdge(String relationName, String sourceClassName, String sourceObjId, String targetClassName, String targetObjId, String sandboxId, String domainId) throws Exception {
		Map<String, Object> jsonRule = jsonRuleDao.adapterView(domainId);
		Map<String, Object> relationship_rule = (Map<String, Object>)jsonRule.get("relationship_rule");
		if (relationship_rule.get(relationName) != null) {
			DataAdapter adapter = getDataAdapter(domainId, jsonRule, sandboxId);
			adapter.deleteEdge(sandboxId, relationName, sourceClassName, sourceObjId, targetClassName, targetObjId);
		} else {
			throw new Exception(langService.get(businessConfigService.get(domainId).getLang(), "WriteFunctionOperation.relationNotExist") + "[" + relationName + "]");
		}
	}

	@Override
	public Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId, UserDataPermission permission) throws Exception {
		Map<String, Object> jsonRule = jsonRuleDao.adapterView(domainId);
		DataAdapter adapter = getDataAdapter(domainId, jsonRule, sandboxId);
		return adapter.query(dsl, sandboxId, domainId, vectorResourceDao, dataRagConfig, permission);
	}
	
	private boolean inSandbox(String sandboxId) {
		return sandboxId != null && !"".equals(sandboxId.trim());
	}
	
	/** Read the object's current vector attribute via a class def whose className already carries the sandbox prefix. */
	private JSONArray readVectorAttr(DataAdapter adapter, Map<String, Object> classDef, String prefixClassName, String attrName, String prefixObjectId) throws Exception {
		Map<String, Object> prefixClassDef = new HashMap<>(classDef);
		prefixClassDef.put("className", prefixClassName);
		return adapter.queryVectorAttr(prefixClassDef, attrName, prefixObjectId);
	}
	
	/** Write the object's vector attribute back through the plain class def + plain object id; the adapter re-applies the sandbox prefix. */
	private void writeVectorAttr(DataAdapter adapter, Map<String, Object> classDef, String attrName, String objectId, String sandboxId, JSONArray vectorAttr) throws Exception {
		String pkField = DslUtil.getPrimaryKey(classDef);
		JSONObject setValues = new JSONObject();
		setValues.put(attrName, vectorAttr);
		JSONObject where = new JSONObject();
		where.put("field", pkField);
		where.put("operator", "=");
		where.put("value", objectId);
		adapter.updateObjects(sandboxId, classDef, setValues, where);
	}
	
	@Override
	public void appendVector(String className, String attrName, String objectId, String content, InputStream is, String suffix, String fileName, String sandboxId, String domainId) throws Exception {
        appendVectorAndReturn(className,attrName,objectId,content,is,suffix,fileName,sandboxId,domainId);
    }
    @Override
    public VectorResource appendVectorAndReturn(String className,String attrName,String objectId,String content,InputStream is,String suffix,String fileName,String sandboxId,String domainId) throws Exception {

		Map<String, Object> classDef = getClassDefByClassName(className, domainId);
		if (classDef == null) {
			throw new Exception(langService.get(businessConfigService.get(domainId).getLang(), "WriteFunctionOperation.classNotExist") + "[" + className + "]");
		}
        if(!collectVectorAttrs(classDef).contains(attrName)) throw new IllegalArgumentException("attrName: not an enabled vector attribute: "+attrName);
		DataAdapter adapter = getDataAdapter(domainId, sandboxId);
		boolean sandbox = inSandbox(sandboxId);
		String prefixClassName = sandbox ? adapter.sandboxClassName(sandboxId, className) : className;
		String prefixObjectId = sandbox ? adapter.sandboxObjectId(sandboxId, className, objectId) : objectId;
		
		VectorResource resource = new VectorResource();
		resource.setClassName(prefixClassName);
		resource.setAttrName(attrName);
		resource.setObjectId(prefixObjectId);
		resource.setContent(content);
		resource.setName(VectorResource.normalizeName(fileName));
		VectorResource saved = sandbox
			? vectorResourceDao.insert(resource, is, suffix, domainId, null, adapter.sandboxVectorTable(prefixClassName, attrName))
			: vectorResourceDao.insert(resource, is, suffix, domainId);
		if (saved == null) {
			throw new Exception("Failed to save vector resource for class [" + className + "] attr [" + attrName + "]");
		}
		
		JSONArray current = readVectorAttr(adapter, classDef, prefixClassName, attrName, prefixObjectId);
		JSONArray updated = new JSONArray();
		boolean exists = false;
		for (int i = 0; i < current.size(); i++) {
			JSONObject item = current.getJSONObject(i);
			if (saved.getPath().equals(item.getString("path"))) {
				exists = true;
			}
			updated.add(item);
		}
		if (!exists) {
			JSONObject newItem = new JSONObject();
			newItem.put("path", saved.getPath());
			newItem.put("text", content);
			String originalName = VectorResource.normalizeName(saved.getName());
			if (originalName != null) {
				newItem.put("name", originalName);
			}
			updated.add(newItem);
		}
		writeVectorAttr(adapter, classDef, attrName, objectId, sandboxId, updated);
        return saved;
	}
	
	@Override
	public void updateVector(String className, String attrName, String objectId, String fileId, String content, InputStream is, String sandboxId, String domainId) throws Exception {
		Map<String, Object> classDef = getClassDefByClassName(className, domainId);
		if (classDef == null) {
			throw new Exception(langService.get(businessConfigService.get(domainId).getLang(), "WriteFunctionOperation.classNotExist") + "[" + className + "]");
		}
        if(!collectVectorAttrs(classDef).contains(attrName)) throw new IllegalArgumentException("attrName: not an enabled vector attribute: "+attrName);
		DataAdapter adapter = getDataAdapter(domainId, sandboxId);
		boolean sandbox = inSandbox(sandboxId);
		String prefixClassName = sandbox ? adapter.sandboxClassName(sandboxId, className) : className;
		String prefixObjectId = sandbox ? adapter.sandboxObjectId(sandboxId, className, objectId) : objectId;
		
		String table = adapter.sandboxVectorTable(prefixClassName, attrName);
		vectorResourceDao.update(prefixClassName, attrName, prefixObjectId, fileId, content, is, domainId, table);
		String path = vectorResourceDao.generatePath(prefixClassName, attrName, domainId, fileId, table);
		
		JSONArray current = readVectorAttr(adapter, classDef, prefixClassName, attrName, prefixObjectId);
		JSONArray updated = new JSONArray();
		for (int i = 0; i < current.size(); i++) {
			JSONObject item = current.getJSONObject(i);
			if (path.equals(item.getString("path"))) {
				item.put("text", content);
			}
			updated.add(item);
		}
		writeVectorAttr(adapter, classDef, attrName, objectId, sandboxId, updated);
	}
	
	@Override
	public void deleteVector(String className, String attrName, String objectId, String fileId, String sandboxId, String domainId) throws Exception {
		Map<String, Object> classDef = getClassDefByClassName(className, domainId);
		if (classDef == null) {
			throw new Exception(langService.get(businessConfigService.get(domainId).getLang(), "WriteFunctionOperation.classNotExist") + "[" + className + "]");
		}
        if(!collectVectorAttrs(classDef).contains(attrName)) throw new IllegalArgumentException("attrName: not an enabled vector attribute: "+attrName);
		DataAdapter adapter = getDataAdapter(domainId, sandboxId);
		boolean sandbox = inSandbox(sandboxId);
		String prefixClassName = sandbox ? adapter.sandboxClassName(sandboxId, className) : className;
		String prefixObjectId = sandbox ? adapter.sandboxObjectId(sandboxId, className, objectId) : objectId;
		
		String table = adapter.sandboxVectorTable(prefixClassName, attrName);
		String path = vectorResourceDao.generatePath(prefixClassName, attrName, domainId, fileId, table);
		vectorResourceDao.delete(prefixClassName, attrName, prefixObjectId, path, domainId, table);
		
		JSONArray current = readVectorAttr(adapter, classDef, prefixClassName, attrName, prefixObjectId);
		JSONArray updated = new JSONArray();
		for (int i = 0; i < current.size(); i++) {
			JSONObject item = current.getJSONObject(i);
			if (!path.equals(item.getString("path"))) {
				updated.add(item);
			}
		}
		writeVectorAttr(adapter, classDef, attrName, objectId, sandboxId, updated);
	}
	
	private DataAdapter getDataAdapter(String domainId, String sandboxId) {
		BusinessConfig businessConfig = businessConfigService.get(domainId);
		var adapter = dataAdapterRegistry.create(businessConfig, null);
		return inSandbox(sandboxId) ? adapter.forSandbox(dataSandboxes.resolveTarget(sandboxId, domainId)) : adapter;
	}
	
	private DataAdapter getDataAdapter(String domainId, Map<String, Object> jsonRule, String sandboxId) {
		BusinessConfig businessConfig = businessConfigService.get(domainId);
		var adapter = dataAdapterRegistry.create(businessConfig, jsonRule);
		return inSandbox(sandboxId) ? adapter.forSandbox(dataSandboxes.resolveTarget(sandboxId, domainId)) : adapter;
	}

}
