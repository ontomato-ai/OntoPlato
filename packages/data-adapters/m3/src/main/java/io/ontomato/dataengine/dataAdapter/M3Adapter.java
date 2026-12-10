package io.ontomato.dataengine.dataAdapter;

import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import java.util.TimeZone;
import java.util.TreeSet;
import java.util.UUID;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.client.SimpleClientHttpRequestFactory;
import org.springframework.util.LinkedMultiValueMap;
import org.springframework.util.MultiValueMap;
import org.springframework.web.client.RestTemplate;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.bean.DslConsanguinity;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.util.ErrorText;
import io.ontomato.dataengine.bean.DslExecutionResult;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DslUtil;
import io.ontomato.dataengine.util.HttpRequestUtil;
import io.ontomato.dataengine.util.JSONCheckUtil;

import lombok.extern.slf4j.Slf4j;

@Slf4j
public class M3Adapter extends SandboxDataAdapter {

	private static final String SCRIPT_PATH = "/script/exec/js?filepath=/matrix/uino/aisearch.js&issys=true";
	/** A class path, {@code /namespace/name}: neither part may hold a slash, whitespace or a control character. */
	private static final Pattern CLASS_PATH = Pattern.compile("/([^/\\s\\p{Cntrl}]+)/([^/\\s\\p{Cntrl}]+)");

	private final String mqlUrl;
	private final String scriptUrl;
	private final String authorization;
	private final RestTemplate restTemplate = new RestTemplate();
	private List<Map<String, Object>> classDefs;

	/**
	 * The domain's relationship rule ({@code relation -> {fromclass, toclass}}). M3 writes a relation through a
	 * field update and answers {@code success} even when the relation has no edge type registered, so the rule is
	 * the only side that knows which relations exist; a relation outside it is refused rather than dropped.
	 */
	private final Map<String, Object> relationshipRule;

	/**
	 * The time zone a literal time condition is converted in before M3 receives it. M3 requires epoch
	 * millis, so this is the one adapter that must interpret a time zone; null means the process
	 * default (the deployment time zone).
	 */
	private final TimeZone timeConditionZone;

	/** The connection's url is the M3 server's host:port; company, user and password make its Basic credential. */
	public M3Adapter(DataAdapterConnection connection, List<Map<String, Object>> classDefs) {
		this(connection, classDefs, null, null);
	}

	public M3Adapter(DataAdapterConnection connection, List<Map<String, Object>> classDefs, TimeZone timeConditionZone) {
		this(connection, classDefs, timeConditionZone, null);
	}

	public M3Adapter(DataAdapterConnection connection, List<Map<String, Object>> classDefs, TimeZone timeConditionZone,
			Map<String, Object> relationshipRule) {
		this.mqlUrl = "http://" + connection.get("url") + "/mxobject/mql";
		this.scriptUrl = "http://" + connection.get("url") + SCRIPT_PATH;
		String credential = connection.get("company") + "." + connection.get("user") + ":" + connection.get("password");
		this.authorization = "Basic " + Base64.getEncoder().encodeToString(credential.getBytes(StandardCharsets.UTF_8));
		this.classDefs = classDefs;
		this.timeConditionZone = timeConditionZone;
		this.relationshipRule = relationshipRule;
	}

	/**
	 * M3 answers {@code success} and writes nothing when the relation name has no edge type registered, so an
	 * unknown relation would be dropped silently; M3 exposes no system table that lists edge types, so the
	 * domain's relationship rule is the check — the same source the SQL adapters resolve their join fields from.
	 */
	private void checkRelation(String relationName) throws Exception {
		if (relationshipRule != null && !relationshipRule.containsKey(relationName)) {
			throw new Exception("Unknown relationship '" + relationName + "'; the domain declares "
					+ relationshipRule.keySet());
		}
	}

	/** M3 stores time conditions as epoch millis, so a literal value must be converted before it is sent. */
	@Override
	public boolean timeConditionsAsEpochMillis() {
		return true;
	}

	/** M3 natively evaluates {@code conditions.timeseries} conditions. */
	@Override
	public boolean supportsTimeseriesCondition() {
		return true;
	}

	@Override
	public TimeZone timeConditionZone() {
		return timeConditionZone;
	}

	@Override
	public Connection openConnection() throws SQLException {
		throw new UnsupportedOperationException("M3 is not a JDBC data source");
	}

	/** Lists the M3 classes with one MQL statement, bounded by the same fixed timeout as the JDBC test. */
	@Override
	public JSONObject testConnection() throws Exception {
		SimpleClientHttpRequestFactory bounded = new SimpleClientHttpRequestFactory();
		bounded.setConnectTimeout((int) DataAdapterConnectionTester.TIMEOUT_MILLIS);
		bounded.setReadTimeout((int) DataAdapterConnectionTester.TIMEOUT_MILLIS);
		long startNanos = System.nanoTime();
		JSONArray classes = queryMql(new RestTemplate(bounded), "select name from /system/class");
		JSONArray tables = new JSONArray();
		for (int i = 0; i < classes.size(); i++) {
			tables.add(JSONObject.of("name", classes.getJSONObject(i).getString("name"), "type", "TABLE"));
		}
		JSONObject report = new JSONObject();
		report.put("kind", "catalog");
		report.put("databaseProduct", "M3");
		report.put("databaseVersion", "");
		report.put("driverName", "MQL over HTTP");
		report.put("driverVersion", "");
		report.put("catalog", null);
		report.put("schema", null);
		report.put("tables", tables);
		report.put("elapsedMs", (System.nanoTime() - startNanos) / 1_000_000);
		return report;
	}

	@Override
	public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls) throws Exception {
        //Replace non-JSON characters in the LLM output
        queryJson = JSONCheckUtil.correctJson(queryJson);
        JSONObject requestParam = new JSONObject();
        List<JSONObject> dsls = JSONArray.parseArray(queryJson, JSONObject.class);
        // Contract gate: a shape M3 cannot honor is rejected here, with a located violation, instead of
        // being forwarded to the DSL script (which answers with an opaque database error).
        for (JSONObject dsl : dsls) {
            M3DslContractValidator.validate(dsl, classDefs);
            conditionsForAisearch(dsl);
        }
        // The engine's cap is applied here, not left to the bound M3 appends for self-protection: that
        // bound is a black box to this engine (hard-wired in the product, unreported, not stable across
        // versions). -1 = the caller set its own limit, so the answer is complete by definition.
        int defaultedCap = applyDefaultRowLimit(dsls.get(0));
        pinSingleHopTraversal(dsls.get(0));
        if (DslExecutionMode.OPTIMIZED.equals(mode)) { 
        	JSONObject dsl = dsls.get(0);
        	// The in-memory intermediate result does not support arithmetic operations
        	if (everyOutputIsAnAttribute(dsl)) {
        		keepIntermediateInMemory(dsl);
        	}
        	requestParam.put("queryjson",JSON.toJSONString(dsls, Feature.WriteMapNullValue));
        } else {
        	requestParam.put("queryjson",JSON.toJSONString(dsls, Feature.WriteMapNullValue));
        }

        // Create form data
        MultiValueMap<String, String> formData = new LinkedMultiValueMap<>();
        formData.add("input",requestParam.toString());
        HttpEntity<MultiValueMap<String, String>> requestEntity = new HttpEntity<>(formData, headers(MediaType.APPLICATION_FORM_URLENCODED));
        String  strResponseBody = restTemplate.postForEntity(scriptUrl, requestEntity, String.class).getBody();
        JSONObject jsonResponse = JSON.parseObject(strResponseBody);
        String strStatus = jsonResponse.getString("status");
        if(strStatus.toLowerCase().equals("ok")){
            Object dataMessage = jsonResponse.get("message");
            // M3 may return the answer as a JSON array or an already encoded string. getString
            // serializes arrays without null-valued map entries, breaking the declared column set.
            String strDataMessage = dataMessage instanceof String text ? text
                    : JSON.toJSONString(dataMessage, Feature.WriteMapNullValue);
            return markDefaultedTruncation(strDataMessage, defaultedCap, sessionId);
        } else {
        	JSONArray dsl = JSONArray.parse(queryJson);
        	String problem = dsl.getJSONObject(0).getString("problem");
			String databaseError = jsonResponse.getString("message");
			try {
				JSONObject errorMessage = JSONObject.parseObject(databaseError);
				if (errorMessage != null && errorMessage.getString("message") != null) {
					databaseError = errorMessage.getString("message");
				}
			} catch (Exception ignored) {
				// M3 may return either a nested JSON message or plain error text.
			}
			if (databaseError == null || databaseError.isBlank()) {
				databaseError = strResponseBody;
			}
        	JSONObject errRet = new JSONObject();
        	errRet.put("sessionId", sessionId);
        	errRet.put("question", problem);
			errRet.put("error", databaseError);
			throw new Exception(databaseError);
        }
	}

	/**
	 * aisearch.js receives the DSL as is and its handling of a like escape character or of {@code not} has not
	 * been verified. An escaped like pattern is sent without escapes only when that provably changes nothing: no
	 * literal %, _ or \ is in it (a backslash could be aisearch's own escape character). Otherwise it is rejected
	 * rather than letting a value's characters act as a wildcard or an escape.
	 * A {@code not} must still negate exactly one condition.
	 */
	static void conditionsForAisearch(Object node) {
		if (node instanceof JSONArray array) {
			array.forEach(M3Adapter::conditionsForAisearch);
			return;
		}
		if (!(node instanceof JSONObject object)) return;
		if (object.get("not") instanceof JSONArray) DslGrammarValidator.negated(object);
		if ("like".equals(object.getString("operator")) && LikePattern.escaped(object)) {
			LikePattern pattern = LikePattern.of(object, false);
			if (pattern.hasLiteral("%_\\")) {
				throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
						"conditions.properties", "M3 cannot match a literal %, _ or \\ in a like pattern on '"
								+ object.getString("field") + "'");
			}
			object.put("value", pattern.render("%", "_", String::valueOf));
			object.remove("escape");
		}
		object.values().forEach(M3Adapter::conditionsForAisearch);
	}

	/**
	 * Inject the engine's default row cap into the terminal step when the caller omitted
	 * {@code output.limit}, and return the cap the answer must be checked against (-1 when the caller set
	 * an explicit limit — such a result is complete by definition and is never marked).
	 *
	 * <p>One row beyond the cap is asked for, so the answer can tell "exactly the cap exists" from "the
	 * cap dropped rows"; the probe row is removed again when the answer is assembled.</p>
	 */
	private int applyDefaultRowLimit(JSONObject dsl) {
		JSONObject answer = dsl == null ? null : dsl.getJSONObject("answer");
		JSONArray steps = answer == null ? null : answer.getJSONArray("steps");
		if (steps == null || steps.isEmpty()) {
			return -1;
		}
		JSONObject output = steps.getJSONObject(steps.size() - 1).getJSONObject("output");
		if (output == null) {
			return -1;
		}
		JSONObject limit = output.getJSONObject("limit");
		if (limit != null && limit.getInteger("count") != null) {
			return -1;
		}
		int cap = DslRowLimit.defaultRowLimit();
		JSONObject injected = new JSONObject();
		injected.put("count", cap + 1);
		injected.put("offset", limit == null || limit.getInteger("offset") == null ? 0 : limit.getInteger("offset"));
		output.put("limit", injected);
		return cap;
	}

	/**
	 * Mark a defaulted-and-hit cap on the answer and drop the probe row, so a capped result is never
	 * mistaken for a complete one. A source that answers fewer rows than the cap is left untouched.
	 */
	private String markDefaultedTruncation(String message, int defaultedCap, String sessionId) {
		if (defaultedCap < 0 || message == null || message.isBlank()) {
			return message;
		}
		JSONArray answers;
		try {
			answers = JSON.parseArray(message);
		} catch (Exception e) {
			return message;
		}
		boolean marked = false;
		for (int i = 0; i < answers.size(); i++) {
			JSONObject answer = answers.getJSONObject(i);
			JSONArray rows = answer == null ? null : answer.getJSONArray("answer");
			if (rows == null || rows.size() <= defaultedCap) {
				continue;
			}
			JSONArray kept = new JSONArray();
			for (int r = 0; r < defaultedCap; r++) {
				kept.add(rows.get(r));
			}
			answer.put("answer", kept);
			answer.put(DslRowLimit.TRUNCATED, true);
			answer.put(DslRowLimit.ROW_LIMIT, defaultedCap);
			answer.put(DslRowLimit.TRUNCATION_HINT, DslRowLimit.truncationHint(defaultedCap));
			marked = true;
		}
		if (!marked) {
			return message;
		}
		log.warn("[" + sessionId + "] DSL result truncated at the default row limit of " + defaultedCap);
		return answers.toJSONString(Feature.WriteMapNullValue);
	}

	/**
	 * Pin a graph lookup to a single hop. The DSL's own default shape leaves the traversal unbounded
	 * ({@code max_hops: -1}), and M3 answers zero rows for {@code *1..-1} even when the relation exists and is
	 * populated, so a request that does not ask for more than one hop is pinned to {@code 1..1}. A request
	 * that does ask for more is rejected by {@link M3DslContractValidator} rather than narrowed here.
	 */
	private void pinSingleHopTraversal(JSONObject dsl) {
		JSONObject answer = dsl == null ? null : dsl.getJSONObject("answer");
		JSONArray steps = answer == null ? null : answer.getJSONArray("steps");
		if (steps == null) {
			return;
		}
		for (int s = 0; s < steps.size(); s++) {
			JSONObject step = steps.getJSONObject(s);
			JSONObject graph = step == null ? null : step.getJSONObject("graph");
			JSONArray patterns = graph == null ? null : graph.getJSONArray("patterns");
			if (patterns == null) {
				continue;
			}
			for (int p = 0; p < patterns.size(); p++) {
				JSONObject pattern = patterns.getJSONObject(p);
				if (pattern == null) {
					continue;
				}
				for (String key : new String[] {"relationship", "relationships"}) {
					JSONArray relationships = pattern.getJSONArray(key);
					if (relationships == null) {
						continue;
					}
					for (int r = 0; r < relationships.size(); r++) {
						JSONObject relationship = relationships.getJSONObject(r);
						if (relationship != null) {
							relationship.put("min_hops", 1);
							relationship.put("max_hops", 1);
						}
					}
				}
			}
		}
	}

	@Override
	public String getSampleDataFileName(String sampleDataDirName, String className) {
		return "conf/" + sampleDataDirName + className + ".json";
	}

	@Override
	public String querySampleDataByClassName(String className, List<String> attrs) {
		String sampleDataContent = "";
		
		String select = "";
    	for (int i = 0; i < attrs.size(); i++) {
    		select += attrs.get(i);
    		if (i < attrs.size() - 1) {
    			select += ", ";
    		}
    	}
    	String mql = "select " + select + " from " + className + " limit 1 with timeout=6m";
    	try {
    		JSONArray data = queryMql(mql);
            if (data.size() > 0) {
            	JSONObject datum = data.getJSONObject(0);
            	Set<String> keys = datum.keySet();
            	for (String key : keys) {
            		Object value = datum.get(key);
            		if (value != null && value instanceof String) {
            			String str = (String)value;
            			if (str.length() > 100) {
            				datum.put(key, str.substring(0, 100) + "...");
            			}
            		}
            	}
            	sampleDataContent = datum.toString();
            } else {
            	sampleDataContent = className + " class has no data";
            }
    	} catch (Exception e) {
    		log.error(e.getMessage(), e);
    		sampleDataContent = "Failed to get sample data for class [" + className + "]";
    	}
		
        return sampleDataContent;
	}
	
	/** Runs one MQL statement and returns its rows; a status other than ok fails with M3's message. */
	private JSONArray queryMql(String mql) throws Exception {
		return queryMql(restTemplate, mql);
	}

	private JSONArray queryMql(RestTemplate restTemplate, String mql) throws Exception {
        JSONObject jsonResponse = JSON.parseObject(postMql(restTemplate, mql));
        String status = jsonResponse.getString("status");
        if ("ok".equals(status)) {
        	return jsonResponse.getJSONArray("message");
        } else {
        	throw new Exception(jsonResponse.getString("message"));
        }
	}

	/** Runs one structure statement whose response is not read, as the sandbox setup always has. */
	private void executeMql(String mql) {
		var result = JSON.parseObject(postMql(restTemplate, mql));
		if (!"ok".equals(result.getString("status"))) {
			throw new IllegalStateException(result.getString("message"));
		}
	}

	private String postMql(RestTemplate restTemplate, String mql) {
    	MultiValueMap<String, String> formData = new LinkedMultiValueMap<>();
        formData.add("mql", mql);
        HttpEntity<MultiValueMap<String, String>> requestEntity = new HttpEntity<>(formData, headers(MediaType.APPLICATION_FORM_URLENCODED));
        String strResponseBody = restTemplate.postForEntity(mqlUrl, requestEntity, String.class).getBody();
        return strResponseBody;
	}

	/** Runs one parameterized write ({"mql", "values"} as JSON); the response is not read, as before. */
	private void writeMql(String mql, List<List> values) {
		Map<String, Object> body = new HashMap<>();
		body.put("mql", mql);
		body.put("values", values);
		restTemplate.postForEntity(mqlUrl, new HttpEntity<>(body, headers(MediaType.parseMediaType("application/json;charset=utf-8"))), String.class);
	}

	private HttpHeaders headers(MediaType contentType) {
		HttpHeaders headers = new HttpHeaders();
		headers.setContentType(contentType);
        for (String key : java.util.List.of("correlationId", "runId", "sessionId")) {
            String value = org.apache.logging.log4j.ThreadContext.get(key);
            if (value != null) headers.set(io.ontomato.dataengine.logging.ServiceLogContext.header(key), value);
        }
		headers.add("Authorization", authorization);
		return headers;
	}

	/** Whether every output of the DSL reads an attribute; only then can its intermediate result stay in memory. */
	private boolean everyOutputIsAnAttribute(JSONObject dsl) {
		for (DslConsanguinity consanguinity : DslUtil.findConsanguinityFromDsl(dsl, classDefs).values()) {
			if (consanguinity.getAttrName() == null || "".equals(consanguinity.getAttrName().trim())) {
				return false;
			}
		}
		return true;
	}

	/** A two-step DSL hands its first step to the second as an in-memory reference instead of a saved table. */
	private void keepIntermediateInMemory(JSONObject dsl) {
		JSONObject answer = dsl.getJSONObject("answer");
		if (answer != null) {
			JSONArray steps = answer.getJSONArray("steps");
			if (steps != null && steps.size() == 2) {
				JSONObject firstStep = steps.getJSONObject(0);
				JSONObject lastStep = steps.getJSONObject(1);
				String refName = "t" + UUID.randomUUID().toString();
				firstStep.getJSONObject("output").remove("save_table");
				firstStep.put("ref_name", refName);
				firstStep.put("direct_mql", true);
				lastStep.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0).getJSONArray("objects").getJSONObject(0).put("class", "$" + refName);
			}
		}
	}

	/** M3 objects are keyed by their id field (key=manu); insert, edge and sandbox handling all match on id. */
	@Override
	public void validatePrimaryKeyName(String attrName) throws Exception {
		if (!"id".equals(attrName)) {
			throw new Exception("The primary key field of an M3 object class must be id");
		}
	}

	@Override
	public String sandboxClassName(String sandboxId, String className) {
		if (sandboxTarget != null) return "/" + sandboxTarget.namespace() + "/" + sandboxTarget.classTable(className).substring(sandboxTarget.namespace().length() + 1);
		String cn = className.indexOf("/") == 0 ? className.substring(1) : className;
		cn = cn.substring(cn.indexOf("/") + 1);
		return "/" + sandboxId + "/" + cn;
	}

	@Override
	public String sandboxObjectId(String sandboxId, String objectId) {
		return (sandboxTarget == null ? sandboxId : sandboxTarget.namespace() + "_") + objectId;
	}

	/**
	 * M3 names a class by its path, {@code /namespace/name}, and a domain's classes stay in the namespaces its
	 * model already uses: the domain's connection reads and writes there.
	 */
	@Override
	public Optional<ClassNameRejection> rejectClassName(String className) {
		Set<String> namespaces = new TreeSet<>();
		for (Map<String, Object> classDef : classDefs) {
			Matcher existing = CLASS_PATH.matcher((String) classDef.get("className"));
			if (existing.matches()) {
				namespaces.add(existing.group(1));
			}
		}
		Matcher path = CLASS_PATH.matcher(className);
		if (namespaces.isEmpty()) {
			return path.matches() ? Optional.empty()
					: Optional.of(new ClassNameRejection("Admin.class.m3PathError", List.of()));
		}
		if (path.matches() && namespaces.contains(path.group(1))) {
			return Optional.empty();
		}
		return Optional.of(new ClassNameRejection("Admin.class.m3NamespaceError", List.of(String.join(", ", namespaces))));
	}

    @Override public void createRecordedNamespaces(String namespace,List<String> classes,java.util.function.Consumer<JSONObject> save) {
      createNamespace(namespace);
      save.accept(JSONObject.of("kind","namespace","name",namespace));
    }
    @Override public JSONObject createRecordedClass(String namespace,Map<String,Object> definition) {
      createClass(namespace,definition);
      return sandboxClassArtifact(namespace, (String) definition.get("className"));
    }

    @Override
    public JSONObject sandboxClassArtifact(String namespace, String name) {
      return JSONObject.of("kind", "namespace-member", "name", sandboxClassName(namespace, name));
    }

    @Override
    public JSONObject sandboxEdgeArtifact(String name) {
      return null;
    }
    @Override public void dropRecordedResource(JSONObject resource) {
      if("namespace".equals(resource.getString("kind"))) dropNamespace(resource.getString("name"));
      else if("namespace-member".equals(resource.getString("kind"))) executeMql("drop class "+resource.getString("name"));
      else throw new IllegalArgumentException("Unknown sandbox resource: "+resource);
    }

    @Override
    public SandboxCapability probeSandboxPermission(String deployTag) {
      return SandboxCapability.probe(deployTag,
          name -> executeMql("create class /" + name + " () with key=manu"),
          name -> executeMql("drop class /" + name));
    }

    @Override
    public List<JSONObject> listSandboxArtifacts(String deploymentPrefix) {
      try {
        var classes = queryMql(restTemplate, "select name from /system/class");
        return classes.toJavaList(JSONObject.class).stream()
            .map(row -> row.getString("name"))
            .filter(name -> name.startsWith("/" + deploymentPrefix))

            .sorted(java.util.Comparator.comparingInt(String::length).reversed())
            .map(name -> {
              var path = name.substring(1).split("/");
              if (path.length == 1 && path[0].matches(deploymentPrefix + "[a-z0-9]{8}")) {
                return JSONObject.of("kind", "namespace", "name", path[0]);
              }
              return JSONObject.of("kind", "namespace-member", "name", name);
            }).toList();
      } catch (Exception failure) {
        throw new IllegalStateException("Cannot list sandbox classes: " + failure.getMessage(), failure);
      }
    }

	@Override
	public boolean supportsSandbox() { return true; }

    @Override
	public void createNamespace(String namespace) {
		String mql = "create class if not exists /" + namespace + " ( )with autosearch=true , version=false , key=manu, alias='" + namespace + "' , namespace='" + namespace + "' ";
		executeMql(mql);
	}

	@Override
	public void truncateNamespace(String namespace) {
		String mql = "delete from /" + namespace + "/";
		executeMql(mql);
	}

	@Override
	public void dropNamespace(String namespace) {
		String mql = "drop class /" + namespace + "/";
		executeMql(mql);
	}

	@Override
	public void createClass(String namespace, Map<String, Object> classDef) {
		String className = (String) classDef.get("className");

		String fullClassName = sandboxClassName(namespace, className);
		String nickname = fullClassName.substring(1).replace("/", "_");

		List<Map<String, Object>> attrs = (List<Map<String, Object>>) classDef.get("attrs");
		List<String> fields = new ArrayList<String>();
		List<String> fieldNames = new ArrayList<String>();
		if (attrs != null) {
			for (Map<String, Object> attr : attrs) {
				if (attr.get("enable") == null || (Boolean)attr.get("enable")) {
					String name = (String) attr.get("name");
					String type = (String) attr.get("type");
					if ("bucket".equals(type)) {
						throw bucketUnsupported(name);
					}
					if (name != null && isSupportedType(type)) {
						fields.add(name + " " + storageType(type));
						fieldNames.add(name);
					}
				}
			}
		}

		StringBuilder mql = new StringBuilder();
		mql.append("create class if not exists ").append(fullClassName).append(" ( \n");
		for (String field : fields) {
			mql.append(" ").append(field).append(" ,\n");
		}
		mql.append("\n");
		mql.append(" index( ").append(String.join(",", fieldNames)).append(") \n");
		mql.append("\n");
		mql.append("\n");
		mql.append(" )with core=local , autosearch=true , version=false , key=manu , nickname='").append(nickname).append("' ");

		executeMql(mql.toString());
	}
	
	/**
	 * M3 keeps a bucket attribute in a time-series backend, and this adapter does not write bucket values. Such
	 * an attribute is refused loudly instead of being dropped from the statement, which is what the
	 * {@code isSupportedType} filter would otherwise do silently.
	 */
	private UnsupportedDataAdapterOperationException bucketUnsupported(String attrName) {
		return new UnsupportedDataAdapterOperationException("M3",
				"writing the bucket attribute '" + attrName + "'");
	}

	/** The names of the class's enabled bucket attributes. */
	private Set<String> bucketAttrs(Map<String, Object> classDef) {
		Set<String> names = new HashSet<String>();
		if (classDef == null) {
			return names;
		}
		List<Map<String, Object>> attrDefs = (List<Map<String, Object>>)classDef.get("attrs");
		if (attrDefs != null) {
			for (Map<String, Object> attrDef : attrDefs) {
				if ((attrDef.get("enable") == null || (Boolean)attrDef.get("enable"))
						&& "bucket".equals(attrDef.get("type"))) {
					names.add((String)attrDef.get("name"));
				}
			}
		}
		return names;
	}

	private String storageType(String type) {
		return switch (type) {
			case "varchar", "text", "int", "long", "double", "date", "timestamp" -> type;
			case "float" -> "double";
			case "boolean" -> "int";
			case "datetime" -> "timestamp";
			case "vector" -> "text";
			default -> null;
		};
	}

	private boolean isSupportedType(String type) {
		return storageType(type) != null;
	}

	@Override
	public void createEdgeType(String namespace, String edgeName) {
		String mql = "create edge type " + namespace + "." + edgeName + ";";
		executeMql(mql);
	}

	@Override
	public void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) throws Exception {
		boolean inSandbox = inSandbox(namespace);
		String className = (String) classDef.get("className");
		String fullClassName = inSandbox ? sandboxClassName(namespace, className) : className;

		// Field list
		int idIndex = -1;
		List<String> fields = new ArrayList<String>();
		Map<String, String> attrTypeMap = new HashMap<String, String>();
		if (classDef.get("attrs") != null) {
			List<Map<String, Object>> attrDefs = (List<Map<String, Object>>)classDef.get("attrs");
			for (Map<String, Object> attrDef : attrDefs) {
				if (attrDef.get("enable") == null || (Boolean)attrDef.get("enable")) {
					String type = (String) attrDef.get("type");
					if ("bucket".equals(type)) {
						throw bucketUnsupported((String)attrDef.get("name"));
					}
					if (isSupportedType(type)) {
						if ("id".equals(attrDef.get("name"))) {
							idIndex = fields.size();
						}
						fields.add((String)attrDef.get("name"));
						attrTypeMap.put((String)attrDef.get("name"), type);
					}
				}
			}
		}

		if (idIndex >= 0) {
			// Build mql: insert into /aaa/bbb(f1,f2,...) values(?,?,...)
			StringBuilder mql = new StringBuilder();
			mql.append("insert into ").append(fullClassName).append("(");
			mql.append(String.join(",", fields));
			mql.append(") values(");
			for (int i = 0; i < fields.size(); i++) {
				if (i > 0) {
					mql.append(",");
				}
				mql.append("?");
			}
			mql.append(")");

			// Data: take the value from each object in field order
			List<List> listValues = new ArrayList<List>();
			for (int i = 0; i < objs.size(); i++) {
				JSONObject obj = objs.getJSONObject(i);
				if (obj.get("id") == null || "".equals(obj.getString("id").trim())) {
					throw new Exception("The insert statement must contain the id field");
				}
				List<Object> row = new ArrayList<Object>();
				for (String field : fields) {
					Object value = obj.get(field);
					if (inSandbox && "id".equals(field)) {
                        value = sandboxObjectId(namespace, String.valueOf(value));
					}
					value = normalizeVectorValue(attrTypeMap.get(field), value);
					row.add(value);
				}
				listValues.add(row);
			}

			writeMql(mql.toString(), listValues);
		} else {
			throw new Exception("The insert statement must contain the id field");
		}
	}

	/**
	 * A vector attribute is stored as a text column holding the JSON array string {@code [{"path":"...","text":"..."},...]}.
	 * Serialize a non-string value (typically a JSONArray) to that string form before writing.
	 */
	private Object normalizeVectorValue(String type, Object value) {
		if ("boolean".equals(type) && value instanceof Boolean flag) {
			return flag ? 1 : 0;
		}
		if ("vector".equals(type) && value != null && !(value instanceof String)) {
			return JSON.toJSONString(value);
		}
		return value;
	}
	
	private boolean inSandbox(String sandboxId) {
		return sandboxId != null && !"".equals(sandboxId.trim());
	}

	@Override
	public void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where) throws Exception {
		boolean inSandbox = inSandbox(namespace);
		String className = (String) classDef.get("className");
		String fullClassName = inSandbox ? sandboxClassName(namespace, className) : className.trim();
		
		String setStr = "";
		List<Object> params = new ArrayList<Object>();
		Set<String> attrNames = new HashSet<String>();
		Map<String, String> attrTypeMap = new HashMap<String, String>();
		List<Map<String, Object>> attrDefs = (List<Map<String, Object>>)classDef.get("attrs");
		for (Map<String, Object> attrDef : attrDefs) {
			if (attrDef.get("enable") == null || (Boolean)attrDef.get("enable")) {
				String type = (String) attrDef.get("type");
				if (isSupportedType(type)) {
					attrNames.add((String)attrDef.get("name"));
					attrTypeMap.put((String)attrDef.get("name"), type);
				}
			}
		}
		Set<String> bucketNames = bucketAttrs(classDef);
		for (String key : setValues.keySet()) {
			if ("id".equals(key)) {
				throw new Exception("Updating the id field is not allowed");
			}
			if (bucketNames.contains(key)) {
				throw bucketUnsupported(key);
			}
			if (attrNames.contains(key)) {
				setStr += key + " = ?,";
				params.add(normalizeVectorValue(attrTypeMap.get(key), setValues.get(key)));
			}
		}
		if (setStr.length() > 0) {
			setStr = setStr.substring(0, setStr.length() - 1);
		}
		
		String mql = "update " + fullClassName + " set " + setStr;
		String whereStr = generateWhere(where, namespace, inSandbox);
		if (!"".equals(whereStr.trim())) {
			// The where fragment carries its values as literals, so only the set values stay bound.
			mql += " where " + whereStr;
		}
		
		List<List> p = new ArrayList<List>();
		p.add(params);
		writeMql(mql, p);
	}
	
	/** The where fragment of a write statement, with every condition value already rendered as a literal. */
	private String generateWhere(JSONObject condition, String sandboxId, boolean inSandbox) {
		String whereStr = "";
	    if (condition != null) {
	        whereStr = buildWhere(condition, true, sandboxId, inSandbox);
	    }
	    return whereStr;
	}
	
	/**
	 * Recursively build the where fragment.
	 *
	 * <p>M3 counts bound parameters unreliably in a write statement: {@code between ? and ?} counts as one
	 * placeholder and a parenthesized {@code or} group loses another, so
	 * {@code set score = ? where age between ? and ?} (3 params) is rejected with
	 * {@code '?' and params not match, '?' => 2, params => 3} before anything is written. The write path
	 * therefore renders every condition value as an MQL literal and keeps only the {@code set} values
	 * parameterized; the read path is unaffected because it goes through the DSL.</p>
	 *
	 * @param condition   condition JSON (single-attribute condition or logic condition)
	 * @param topLevel    whether this is the top level (no parentheses at the top level, parentheses for nested logic)
	 */
	private String buildWhere(JSONObject condition, boolean topLevel, String sandboxId, boolean inSandbox) {
        if (topLevel) io.ontomato.dataengine.util.WriteWhereValidator.validateStructure(condition);
	    String operator = condition.getString("operator");
	    if (operator == null) {
	    	operator = "";
	    }

	    // Multi-attribute condition (logic)
	    if (condition.getJSONArray("and") != null && condition.getJSONArray("and").size() > 0 || condition.getJSONArray("or") != null && condition.getJSONArray("or").size() > 0) {
	        String connector;
	        JSONArray list;
	        if (condition.containsKey("and")) {
	            connector = " and ";
	            list = condition.getJSONArray("and");
	        } else if (condition.containsKey("or")) {
	            connector = " or ";
	            list = condition.getJSONArray("or");
	        } else {
	            throw new IllegalArgumentException("Invalid where condition: " + condition);
	        }
	        List<String> parts = new ArrayList<String>();
	        for (int i = 0; i < list.size(); i++) {
	            parts.add(buildWhere(list.getJSONObject(i), false, sandboxId, inSandbox));
	        }
	        String joined = String.join(connector, parts);
	        return topLevel ? joined : "(" + joined + ")";
	    }

	    // Single-attribute condition
	    String field = condition.getString("field");
	    switch (operator) {
	        case "=":
	        case "!=":
	        case ">":
	        case ">=":
	        case "<":
	        case "<=":
	        case "like":
	        	Object value = condition.get("value");
	        	if (inSandbox && "id".equals(field) && "=".equals(operator)) {
                    value = sandboxObjectId(sandboxId, String.valueOf(value));
	        	}
	            return field + " " + operator + " " + whereLiteral(value);
	        case "between":
	            JSONArray betweenArr = condition.getJSONArray("value");
	            return field + " between " + whereLiteral(betweenArr.get(0)) + " and " + whereLiteral(betweenArr.get(1));
	        case "in":
	        	List<String> rendered = new ArrayList<String>();
	        	Object rawValue = condition.get("value");
	        	if (rawValue instanceof List) {
	        		for (Object item : (List<?>)rawValue) {
	        			String v = item == null ? null : String.valueOf(item);
	        			if (inSandbox && "id".equals(field) && v != null) {
                            v = sandboxObjectId(sandboxId, String.valueOf(v));
	        			}
	        			rendered.add(whereLiteral(v));
	        		}
	        	}
	            return field + " in ( " + String.join(",", rendered) + " )";
	        case "is":
	            return field + " is null";
	        case "is not":
	            return field + " is not null";
	        default:
	            throw new IllegalArgumentException("Invalid where condition: " + condition);
	    }
	}

	/** One MQL literal for a write-path condition value: numbers and booleans bare, text quoted with '' escaping. */
	private String whereLiteral(Object value) {
		if (value == null) {
			return "null";
		}
		if (value instanceof Number || value instanceof Boolean) {
			return String.valueOf(value);
		}
		return "'" + String.valueOf(value).replace("'", "''") + "'";
	}

	@Override
	public void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) {
		boolean inSandbox = inSandbox(namespace);
		String className = (String) classDef.get("className");
		String fullClassName = inSandbox ? sandboxClassName(namespace, className) : className.trim();
		
		String mql = "delete from " + fullClassName;
		Object whereObj = generateWhere(where, namespace, inSandbox);
		String whereStr = (String)whereObj;
		if (!"".equals(whereStr.trim())) {
			mql += " where " + whereStr;
		}
		
		List<List> p = new ArrayList<List>();
		p.add(new ArrayList<Object>());
		writeMql(mql, p);
	}

	@Override
	public void createEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		checkRelation(relationName);
		boolean inSandbox = inSandbox(namespace);
		String fullSourceClassName = sourceClassName;
		if (inSandbox) {
			fullSourceClassName = sandboxClassName(namespace, sourceClassName);
			
			sourceObjId = sandboxObjectId(namespace, sourceObjId);
			targetObjId = sandboxObjectId(namespace, targetObjId);
		}
		
		String mql = "update " + fullSourceClassName + " set " + relationName + " = " + relationName + " + ? where id = ?";
		List<Object> params = new ArrayList<Object>();
		params.add(targetObjId);
		params.add(sourceObjId);
		List<List> p = new ArrayList<List>();
		p.add(params);
		writeMql(mql, p);
	}

	@Override
	public void deleteEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		checkRelation(relationName);
		boolean inSandbox = inSandbox(namespace);
		String fullSourceClassName = sourceClassName;
		if (inSandbox) {
			fullSourceClassName = sandboxClassName(namespace, sourceClassName);
			
			sourceObjId = sandboxObjectId(namespace, sourceObjId);
			targetObjId = sandboxObjectId(namespace, targetObjId);
		}
		
		String mql = "update " + fullSourceClassName + " set " + relationName + " = " + relationName + " - ? where id = ?";
		List<Object> params = new ArrayList<Object>();
		params.add(targetObjId);
		params.add(sourceObjId);
		List<List> p = new ArrayList<List>();
		p.add(params);
		writeMql(mql, p);
	}
	
	@Override
	public JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) throws Exception {
		String fullClassName = (String) classDef.get("className");
		String mql = "select " + attrName + " from " + fullClassName + " where id = '" + objectId.replace("'", "''") + "'";
		JSONArray rows = queryMql(mql);
		if (rows == null || rows.isEmpty()) {
			throw new IllegalArgumentException("Object " + objectId + " of class " + fullClassName + " does not exist");
		}
		Object value = rows.getJSONObject(0).get(attrName);
		return DslUtil.parseVectorAttr(value);
	}

	@Override
	public Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId, VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig, UserDataPermission permission) throws Exception {
		boolean inSandbox = inSandbox(sandboxId);
		Map<String, Object> jsonRule = new HashMap<String, Object>();
		jsonRule.put("classDef", classDefs);
		
		JSONArray dsls = new JSONArray();
    	dsls.add(dsl);
		String dslStr = DslUtil.normalizeClassNames(JSONArray.toJSONString(dsls, Feature.WriteMapNullValue), classDefs);
		dslStr = DslUtil.setConditionTimeColumnToCorrectFormat(dslStr, dataRagConfig.getDslMightTimeFormats(), classDefs, timeConditionsAsEpochMillis(), timeConditionZone());
		
		JSONObject dataMap = new JSONObject();
		DslExecutionResult result = null;
		JSONObject data = null;
		if (inSandbox) { // Handle the logic of appending sandboxId to class names in the DSL
			classDefs = sandboxClasses(classDefs);
			var sandboxPermission = sandboxRows(sandboxId, classDefs, permission);
			jsonRule.put("classDef", classDefs);
			for (Map<String, Object> classDef : classDefs) {
				String className = (String)classDef.get("className");
				className = sandboxClassName(sandboxId, className);
				classDef.put("className", className);
			}
			String sandboxDslStr = rewriteSandboxDsl(dslStr, sandboxId, object -> {
				var conditions = object.getJSONObject("conditions");
				if (conditions != null && conditions.getJSONObject("properties") != null) {
					rewriteSandboxConditions(conditions.getJSONObject("properties"), sandboxId);
				}
			});
			result = HttpRequestUtil.executeDsl(dataRagConfig, this, sandboxDslStr, null, true, jsonRule, vectorResourceDao, sandboxPermission, DslExecutionMode.OPTIMIZED, domainId)[1];
			data = result.data();
			Map<String, DslConsanguinity> consanguinityMap = DslUtil.findConsanguinityFromDsl(JSONArray.parseArray(sandboxDslStr).getJSONObject(0), classDefs);
			Set<String> idKeys = new HashSet<String>();
			for (String key : consanguinityMap.keySet()) {
				DslConsanguinity dslConsanguinity = consanguinityMap.get(key);
				if ("id".equals(dslConsanguinity.getAttrName())) {
					idKeys.add(key);
				}
			}
			JSONArray rows = data.getJSONArray("data").getJSONObject(0).getJSONArray("answer");
			for (int i = 0; i < rows.size(); i++) {
				JSONObject row = rows.getJSONObject(i);
				for (String idKey : idKeys) {
					String value = row.getString(idKey);
					if (value != null && value.startsWith(sandboxObjectId(sandboxId, ""))) {
						row.put(idKey, value.substring(sandboxObjectId(sandboxId, "").length()));
					}
				}
			}
		} else {
			result = HttpRequestUtil.executeDsl(dataRagConfig, this, dslStr, null, true, jsonRule, vectorResourceDao, permission, DslExecutionMode.OPTIMIZED, domainId)[1];
			data = result.data();
		}
		
		dataMap.putAll(data);
		if (result.failed()) {
			dataMap.put("error", ErrorText.queryError(result.failure().cause()));
		}
		return dataMap;
	}
	
	private void rewriteSandboxConditions(JSONObject properties, String namespace) {
		for (String connector : List.of("and", "or", "not")) {
			var children = properties.getJSONArray(connector);
			if (children != null) {
				for (var child : children.toJavaList(JSONObject.class)) rewriteSandboxConditions(child, namespace);
			}
		}
		if (!"id".equals(properties.getString("field"))) return;
		var value = properties.get("value");
		if (value instanceof List<?> ids) {
			properties.put("value", ids.stream().map(id -> sandboxObjectId(namespace, String.valueOf(id))).toList());
		} else if (value != null) {
			properties.put("value", sandboxObjectId(namespace, String.valueOf(value)));
		}
	}

}
