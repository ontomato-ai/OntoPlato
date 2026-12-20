package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import io.ontomato.dataengine.config.ControllerConst;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.service.LangService;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.util.WriteWhereValidator;
import jakarta.servlet.http.HttpServletRequest;
import java.io.ByteArrayInputStream;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.List;
import java.util.stream.Collectors;
import org.springframework.http.HttpStatus;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;
import org.springframework.web.server.ResponseStatusException;

import java.io.InputStream;
import java.util.Map;

import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.ResponseBody;
import org.springframework.web.bind.annotation.RestController;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.bean.VectorResource;
import io.ontomato.dataengine.service.WriteFunctionOperationService;

import lombok.extern.slf4j.Slf4j;

@Slf4j
@RestController
@Owned
public class WriteFunctionOperationController {

    @Autowired private HttpServletRequest request;

    @Autowired private JSONRuleDao jsonRuleDao;

    @Autowired(required = false) private LangService langService;

    @Autowired(required = false) private QueryGrantService queryGrantService;

    @SuppressWarnings("unchecked")
    private JSONObject validatedWhere(Object raw, String className, String domainId) {
        WriteWhereValidator.validateStructure(raw);
        var classes = (List<Map<String, Object>>) jsonRuleDao.query(domainId).get("classDef");
        var classDef = classes.stream().filter(c -> className.equals(c.get("className"))).findFirst()
                .orElseThrow(() -> new IllegalArgumentException("Unknown class: " + className));
        var attrs = (List<Map<String, Object>>) classDef.get("attrs");
        var fields = attrs.stream().filter(a -> !Boolean.FALSE.equals(a.get("enable")))
                .map(a -> (String) a.get("name")).collect(Collectors.toSet());
        return WriteWhereValidator.validate(raw, fields::contains);
    }

    private void checkClasses(String... names) {
        JSONObject claims = grant();
        String lang = requestLang();
        if (queryGrantService != null) {
            queryGrantService.enforceWriteClasses(claims, lang, langService, names);
        } else {
            QueryGrantService.requireWriteClasses(claims, lang, langService, names);
        }
    }

    private String requestLang() {
        HttpServletRequest currentRequest = current();
        String lang = currentRequest.getHeader(ControllerConst.LANG_HEADER_KEY);
        if (lang == null || lang.isBlank()) lang = currentRequest.getHeader("Accept-Language");
        return lang == null || lang.isBlank() ? "en" : lang;
    }

    private static String errorMessage(Exception e) {
        if (e instanceof ResponseStatusException status && status.getReason() != null && !status.getReason().isBlank()) {
            return status.getReason();
        }
        return e.getMessage();
    }
	
	@Autowired
	private WriteFunctionOperationService writeFunctionOperationService;

	private boolean syncWriteService() {
		String expected = System.getenv("DATA_ENGINE_SYNC_WRITE_TOKEN");
		String provided = current().getHeader("X-Data-Sync-Write-Token");
		if (expected == null || expected.isBlank() || provided == null) return false;
		return java.security.MessageDigest.isEqual(expected.getBytes(StandardCharsets.UTF_8), provided.getBytes(StandardCharsets.UTF_8));
	}

	/** Returns {sandboxId, domainId}: service-token callers carry them in the payload; readers keep their query grant. */
	private String[] syncWriteContext(JSONObject param, String... classes) throws Exception {
		if (syncWriteService()) {
			// A platform write may target the domain's real business data source; only an explicitly supplied
			// sandbox id selects the (validated) sandbox adapter, so an absent/empty sandbox is allowed here.
			String sandboxId = param.getString("sandboxId");
			return new String[] { sandboxId == null ? "" : sandboxId, requiredText(param, "domainId") };
		}
		previewRefusal();
		checkClasses(classes);
		JSONObject live = grant();
		return new String[] { live.getString("sandboxId"), live.getString("domainId") };
	}

	@PostMapping("/writeFunctionOperation/insert")
    @ResponseBody
    public JSONObject insert(@RequestBody JSONObject param) throws Exception {
		previewRefusal();
		JSONObject ret = new JSONObject();
		try {
			String className = requiredText(param, "className");
            checkClasses(className);
			String sandboxId = grant().getString("sandboxId");
			String domainId = grant().getString("domainId");
			if (!(param.get("objs") instanceof List<?>)) throw new IllegalArgumentException("objs: expected a nonempty array of object dictionaries");
            JSONArray objs = param.getJSONArray("objs");
			writeFunctionOperationService.insert(className, objs, sandboxId, domainId);
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }
	
	@PostMapping("/writeFunctionOperation/batchUpsert")
    @ResponseBody
    public JSONObject batchUpsert(@RequestBody JSONObject param) throws Exception {
		JSONObject ret = new JSONObject();
		try {
			String className = requiredText(param, "className");
			String[] context = syncWriteContext(param, className);
			String sandboxId = context[0];
			String domainId = context[1];
			JSONArray objs = param.getJSONArray("objs");
			ret.put("count", writeFunctionOperationService.batchUpsert(className, objs, sandboxId, domainId));
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }

	@PostMapping("/writeFunctionOperation/batchDelete")
    @ResponseBody
    public JSONObject batchDelete(@RequestBody JSONObject param) throws Exception {
		JSONObject ret = new JSONObject();
		try {
			String className = requiredText(param, "className");
			String[] context = syncWriteContext(param, className);
			String sandboxId = context[0];
			String domainId = context[1];
			JSONArray primaryKeys = param.getJSONArray("primaryKeys");
			ret.put("count", writeFunctionOperationService.batchDelete(className, primaryKeys, sandboxId, domainId));
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }

	@PostMapping("/writeFunctionOperation/upsertRelations")
    @ResponseBody
    public JSONObject upsertRelations(@RequestBody JSONObject param) throws Exception {
		JSONObject ret = new JSONObject();
		try {
			JSONArray edges = param.getJSONArray("edges");
			if (edges == null || edges.isEmpty()) throw new IllegalArgumentException("edges: expected a nonempty array");
			java.util.Set<String> classes = new java.util.LinkedHashSet<String>();
			for (int i = 0; i < edges.size(); i++) {
				JSONObject edge = edges.getJSONObject(i);
				classes.add(requiredText(edge, "sourceClassName"));
				classes.add(requiredText(edge, "targetClassName"));
			}
			String[] context = syncWriteContext(param, classes.toArray(new String[0]));
			String sandboxId = context[0];
			String domainId = context[1];
			ret.put("count", writeFunctionOperationService.upsertRelations(edges, sandboxId, domainId));
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }

	@PostMapping("/writeFunctionOperation/materializeSyncTarget")
    @ResponseBody
    public JSONObject materializeSyncTarget(@RequestBody JSONObject param) throws Exception {
		JSONObject ret = new JSONObject();
		try {
			JSONArray classNames = param.getJSONArray("classNames");
			if (classNames == null || classNames.isEmpty()) throw new IllegalArgumentException("classNames: expected a nonempty array");
			java.util.List<String> names = new java.util.ArrayList<String>();
			for (int i = 0; i < classNames.size(); i++) names.add(classNames.getString(i));
			String[] context = syncWriteContext(param, names.toArray(new String[0]));
			String sandboxId = context[0];
			String domainId = context[1];
			JSONObject summary = writeFunctionOperationService.materializeSyncTarget(classNames, param.getJSONArray("edgeTypes"), sandboxId, domainId);
			ret.putAll(summary);
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }

	@PostMapping("/writeFunctionOperation/update")
    @ResponseBody
    public JSONObject update(@RequestBody JSONObject param) throws Exception {
		previewRefusal();
		JSONObject ret = new JSONObject();
		try {
			String className = requiredText(param, "className");
            checkClasses(className);
			String sandboxId = grant().getString("sandboxId");
			String domainId = grant().getString("domainId");
			if (!(param.get("setValues") instanceof Map<?, ?> values) || values.isEmpty())
                throw new IllegalArgumentException("setValues: expected a nonempty object of attribute values; use updateVector for vector attributes");
            JSONObject setValues = param.getJSONObject("setValues");
			JSONObject where = validatedWhere(param.get("where"), className, domainId);
			writeFunctionOperationService.update(className, setValues, where, sandboxId, domainId);
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }
	
	@PostMapping("/writeFunctionOperation/delete")
    @ResponseBody
    public JSONObject delete(@RequestBody JSONObject param) throws Exception {
		previewRefusal();
		JSONObject ret = new JSONObject();
		try {
			String className = requiredText(param, "className");
            checkClasses(className);
			String sandboxId = grant().getString("sandboxId");
			String domainId = grant().getString("domainId");
			JSONObject where = validatedWhere(param.get("where"), className, domainId);
			writeFunctionOperationService.delete(className, where, sandboxId, domainId);
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }
	
	@PostMapping("/writeFunctionOperation/createEdge")
    @ResponseBody
    public JSONObject createEdge(@RequestBody JSONObject param) throws Exception {
		previewRefusal();
		JSONObject ret = new JSONObject();
		try {
			String relationName = requiredText(param, "relationName");
			String sourceClassName = requiredText(param, "sourceClassName");
			String sourceObjId = requiredText(param, "sourceObjId");
			String targetClassName = requiredText(param, "targetClassName");
			String targetObjId = requiredText(param, "targetObjId");
			String sandboxId = grant().getString("sandboxId");
			String domainId = grant().getString("domainId");
			checkClasses(sourceClassName, targetClassName);
            writeFunctionOperationService.createEdge(relationName, sourceClassName, sourceObjId, targetClassName, targetObjId, sandboxId, domainId);
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }
	
	@PostMapping("/writeFunctionOperation/deleteEdge")
    @ResponseBody
    public JSONObject deleteEdge(@RequestBody JSONObject param) throws Exception {
		previewRefusal();
		JSONObject ret = new JSONObject();
		try {
			String relationName = requiredText(param, "relationName");
			String sourceClassName = requiredText(param, "sourceClassName");
			String sourceObjId = requiredText(param, "sourceObjId");
			String targetClassName = requiredText(param, "targetClassName");
			String targetObjId = requiredText(param, "targetObjId");
			String sandboxId = grant().getString("sandboxId");
			String domainId = grant().getString("domainId");
			checkClasses(sourceClassName, targetClassName);
            writeFunctionOperationService.deleteEdge(relationName, sourceClassName, sourceObjId, targetClassName, targetObjId, sandboxId, domainId);
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }
	
    @PostMapping("/writeFunctionOperation/appendVector")
    public JSONObject appendVector(@RequestBody JSONObject body) throws Exception {
		previewRefusal();
        byte[] bytes=vectorBytes(body);
        try(var input=new ByteArrayInputStream(bytes)) {
            checkClasses(requiredText(body, "className"));
            String rawFileName = optionalText(body, "fileName");
            writeFunctionOperationService.appendVector(requiredText(body, "className"),requiredText(body, "attrName"),requiredText(body, "objectId"),body.getString("text"),input,getSuffix(rawFileName),VectorResource.normalizeName(rawFileName),grant().getString("sandboxId"),grant().getString("domainId"));
        }
        return JSONObject.of("success",true);
    }
    @PostMapping("/writeFunctionOperation/updateVector")
    public JSONObject updateVector(@RequestBody JSONObject body) throws Exception {
		previewRefusal();
        byte[] bytes=vectorBytes(body);
        try(var input=new ByteArrayInputStream(bytes)) {
            checkClasses(requiredText(body, "className"));
            writeFunctionOperationService.updateVector(requiredText(body, "className"),requiredText(body, "attrName"),requiredText(body, "objectId"),requiredText(body, "fileId"),body.getString("text"),input,grant().getString("sandboxId"),grant().getString("domainId"));
        }
        return JSONObject.of("success",true);
    }
    private static String requiredText(JSONObject body, String field) {
        if (!(body.get(field) instanceof String value) || value.isBlank())
            throw new IllegalArgumentException(field + ": expected a nonempty string; supply this field as text");
        return value;
    }

    private static String optionalText(JSONObject body, String field) {
        Object raw = body.get(field);
        if (raw == null) return null;
        if (!(raw instanceof String value))
            throw new IllegalArgumentException(field + ": expected a string; supply this field as text");
        return value;
    }

    private static byte[] vectorBytes(JSONObject body) {
        String text = requiredText(body, "text");
        if (body.get("fileBase64") == null) return text.getBytes(StandardCharsets.UTF_8);
        String encoded = requiredText(body, "fileBase64");
        try { return Base64.getDecoder().decode(encoded); }
        catch (IllegalArgumentException invalid) {
            throw new IllegalArgumentException("fileBase64: expected base64 file content; encode the file bytes as base64", invalid);
        }
    }

    private static HttpServletRequest current() {
        return ((ServletRequestAttributes)RequestContextHolder.currentRequestAttributes()).getRequest();
    }

    private JSONObject grant() {
        return (JSONObject)current().getAttribute(QueryGrantService.ATTRIBUTE);
    }

    /**
     * A preview writes business data only inside an action-trial or generation sandbox, where writing and reading it
     * back is the run's own verification; a live write is refused before parameters are read.
     */
    private void previewRefusal() {
        PreviewExecution.refuseLiveWrite(current(), () -> QueryGrantService.target(grant()));
    }

	@PostMapping("/writeFunctionOperation/deleteVector")
    @ResponseBody
    public JSONObject deleteVector(@RequestBody JSONObject param) throws Exception {
		previewRefusal();
		JSONObject ret = new JSONObject();
		try {
			String className = requiredText(param, "className");
            checkClasses(className);
			String attrName = requiredText(param, "attrName");
			String objectId = requiredText(param, "objectId");
			String fileId = requiredText(param, "fileId");
			String sandboxId = grant().getString("sandboxId");
			String domainId = grant().getString("domainId");
			writeFunctionOperationService.deleteVector(className, attrName, objectId, fileId, sandboxId, domainId);
			ret.put("success", true);
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			ret.put("success", false);
			ret.put("message", errorMessage(e));
		}
		return ret;
    }
	
	private String getSuffix(String filename) {
		if (filename == null) {
			return "";
		}
		int idx = filename.lastIndexOf(".");
		if (idx >= 0 && idx < filename.length() - 1) {
			return filename.substring(idx + 1);
		}
		return "";
	}
}
