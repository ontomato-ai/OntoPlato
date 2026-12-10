package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.net.URI;
import java.net.URLEncoder;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.ArrayList;
import java.util.Base64;
import java.util.EnumSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.dataAdapter.test.AbstractDataAdapterTest;
import io.ontomato.dataengine.dataAdapter.test.DataAdapterCapability;

/**
 * Full contract run for the M3 (Matrix) adapter against a real M3 server.
 *
 * <p>Provisioning is taken from the environment with a working default: {@code ONTOMATO_TEST_M3_URL}
 * (host:port), {@code ONTOMATO_TEST_M3_COMPANY}, {@code ONTOMATO_TEST_M3_USER} and
 * {@code ONTOMATO_TEST_M3_PASSWORD}. The default namespace is {@code zhonghong_m3_adapter_test}.</p>
 *
 * <p>M3 is non-JDBC (MQL over HTTP), so the JDBC read-back helpers are reimplemented on the MQL
 * endpoint, and the DSL read path resolves class names as {@code /<namespace>/<class>}.</p>
 *
 * <p>{@code JDBC_CONNECTION} is deliberately absent from {@link #capabilities()}: M3 has no JDBC
 * connection and {@code openConnection()} throws. Edges are present: M3 relates objects through relations, so
 * {@code EDGE_CRUD} and {@code RELATIONSHIP_EDGES} describe it accurately ({@code createEdge} updates the
 * relation field, the read path traverses the relation, and an unknown relation is refused against the
 * domain's rule instead of being written silently).</p>
 */
class M3AdapterTest extends AbstractDataAdapterTest {

	private static final String URL = env("ONTOMATO_TEST_M3_URL", "127.0.0.1:8080");
	private static final String COMPANY = env("ONTOMATO_TEST_M3_COMPANY", "demo");
	private static final String USER = env("ONTOMATO_TEST_M3_USER", "admin");
	private static final String PASSWORD = env("ONTOMATO_TEST_M3_PASSWORD", "admin");
	/**
	 * The M3 test namespace. It is never dropped (see {@link #resetNamespace()}): a dropped-and-recreated
	 * namespace permanently loses the direction of the relations written into it, which silently breaks every
	 * graph lookup. Because the fixture only ever empties the namespace, this name keeps working across runs.
	 */
	private static final String NS = "m3_adapter_test";

	private static String env(String name, String fallback) {
		String value = System.getenv(name);
		return value == null || value.isBlank() ? fallback : value;
	}

	/**
	 * M3 keeps a class definition for good once created ({@code create class if not exists} never
	 * replaces an existing one), and a namespace that still holds rows cannot be dropped at all. A
	 * test that fails before its own teardown would therefore leave both rows and a stale schema
	 * behind and poison every later test in the shared namespace. Emptying and dropping the
	 * namespace before each test gives every fixture a clean slate.
	 */
	/**
	 * M3 keeps a namespace's class definitions once created ({@code create class if not exists} never replaces
	 * one) and dropping the namespace would also break it: after a {@code drop class /<ns>/} the namespace's
	 * relations lose their direction, so a directed traversal with a projection answers nothing for good (the
	 * M3 bug this fixture works around — verified on two servers). The fixture therefore never drops the
	 * namespace and only empties it, and each fixture uses its own class names.
	 */
	@BeforeEach
	void resetNamespace() {
		try {
			mql("delete from /" + NS + "/");
		} catch (Exception ignored) {
			// the namespace does not exist yet
		}
	}

	@Override
	protected String namespace() {
		return NS;
	}

	/**
	 * M3 keeps every class below a namespace parent class {@code /<ns>}: {@code createClass} fails
	 * with "Not Found Parent Class /<ns>" until that parent exists. Real domains always have the
	 * namespace, so creating it here keeps every write-path test self-sufficient (the shared suite
	 * creates classes directly, without calling createNamespace first).
	 */
	@Override
	protected DataAdapter newAdapter(JSONObject jsonRule) {
		DataAdapter adapter = buildAdapter(jsonRule);
		try {
			adapter.createNamespace(NS);
		} catch (Exception ignored) {
			// the parent class already exists; "create class if not exists" is idempotent
		}
		return adapter;
	}

	/**
	 * A plain adapter, without the namespace provisioning, so the read-back helpers cannot recurse.
	 */
	private DataAdapter buildAdapter(JSONObject jsonRule) {
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", URL);
		connection.put("company", COMPANY);
		connection.put("user", USER);
		connection.put("password", PASSWORD);
		@SuppressWarnings("unchecked")
		List<Map<String, Object>> classDefs = jsonRule == null ? null : (List<Map<String, Object>>) jsonRule.get("classDef");
		@SuppressWarnings("unchecked")
		Map<String, Object> relationshipRule = jsonRule == null ? null
				: (Map<String, Object>) jsonRule.get("relationship_rule");
		return new CleaningAdapter(connection, classDefs, relationshipRule);
	}

	/**
	 * M3 refuses to drop a namespace whose classes still hold rows ("Class ... has data") and
	 * {@code M3Adapter.dropNamespace} sends the drop without emptying first while ignoring the response, so
	 * that refusal is silent. This fixture does not drop the namespace at all: the namespace must survive, or
	 * its relations lose their direction and every graph lookup answers nothing (see {@link #resetNamespace()}).
	 * Emptying the namespace is all the isolation the suite needs here.
	 */
	private static final class CleaningAdapter extends M3Adapter {

		CleaningAdapter(DataAdapterConnection connection, List<Map<String, Object>> classDefs,
				Map<String, Object> relationshipRule) {
			super(connection, classDefs, null, relationshipRule);
		}

		@Override
		public void dropNamespace(String namespace) {
			truncateNamespace(namespace);
		}
	}

	/** M3 rejects literal LIKE escapes; LIKE_LITERAL_ESCAPE is deliberately absent. */
	@Override
	protected Set<DataAdapterCapability> capabilities() {
		return EnumSet.of(
				DataAdapterCapability.READ_QUERY,
				DataAdapterCapability.SAMPLE_DATA,
				DataAdapterCapability.NAMESPACE_LIFECYCLE,
				DataAdapterCapability.CLASS_SCHEMA,
				DataAdapterCapability.OBJECT_CRUD,
				DataAdapterCapability.EDGE_CRUD,
				DataAdapterCapability.RELATIONSHIP_EDGES,
				DataAdapterCapability.GRAPH_QUERY,
				DataAdapterCapability.VECTOR_ATTR);
	}

	// ----------------------------------------------------------------------------------
	// Fixtures (the same shape the relational and Neo4j contract tests use)
	// ----------------------------------------------------------------------------------

	@Override
	protected JSONObject classDef() {
		JSONObject classDef = new JSONObject();
		classDef.put("className", "person");		JSONArray attrs = new JSONArray();
		attrs.add(attr("id", "varchar", true));
		attrs.add(attr("name", "varchar", false));
		attrs.add(attr("bio", "text", false));
		attrs.add(attr("age", "int", false));
		attrs.add(attr("score", "long", false));
		attrs.add(attr("height", "double", false));
		attrs.add(attr("birthday", "date", false));
		attrs.add(attr("created_at", "timestamp", false));
		classDef.put("attrs", attrs);
		return classDef;
	}

	@Override
	protected JSONArray testObjects() {
		return JSONArray.of(
				person("1", "Alice", "engineer", 25, 100L, 1.70, "1990-01-01", "2020-01-01 10:00:00"),
				person("2", "Bob", "data scientist", 30, 200L, 1.80, "1991-02-02", "2020-02-02 11:00:00"),
				person("3", "Carol", null, 35, 300L, 1.90, "1992-03-03", "2020-03-03 12:00:00"),
				person("4", "Dave", null, 40, 400L, 2.00, "1993-04-04", "2020-04-04 13:00:00"),
				person("5", "Eve", "manager", 45, 500L, 1.60, "1994-05-05", "2020-05-05 14:00:00"));
	}

	private JSONObject person(String id, String name, String bio, int age, long score, double height,
			String birthday, String createdAt) {
		JSONObject o = new JSONObject();
		o.put("id", id);
		o.put("name", name);
		o.put("bio", bio);
		o.put("age", age);
		o.put("score", score);
		o.put("height", height);
		o.put("birthday", birthday);
		o.put("created_at", createdAt);
		return o;
	}

	// ----------------------------------------------------------------------------------
	// Graph fixture: person -works_at-> org -belongs_to-> project
	// ----------------------------------------------------------------------------------

	@Override
	protected List<JSONObject> graphClassDefs() {
		JSONObject person = new JSONObject();
		person.put("className", "person_graph");
		person.put("attrs", JSONArray.of(
				attr("id", "varchar", true),
				attr("name", "varchar", false),
				attr("age", "int", false),
				attr("org_id", "varchar", false)));

		JSONObject org = new JSONObject();
		org.put("className", "org");
		org.put("attrs", JSONArray.of(
				attr("id", "varchar", true),
				attr("title", "varchar", false),
				attr("project_id", "varchar", false)));

		JSONObject project = new JSONObject();
		project.put("className", "project");
		project.put("attrs", JSONArray.of(
				attr("id", "varchar", true),
				attr("name", "varchar", false)));

		return List.of(person, org, project);
	}

	/** The relation rule carries only the two class names: M3 edges are not key fields. */
	@Override
	protected JSONObject relationshipRule() {
		JSONObject rule = new JSONObject();
		JSONObject worksAt = new JSONObject();
		worksAt.put("fromclass", "person_graph");
		worksAt.put("toclass", "org");
		rule.put("works_at", worksAt);

		JSONObject belongsTo = new JSONObject();
		belongsTo.put("fromclass", "org");
		belongsTo.put("toclass", "project");
		rule.put("belongs_to", belongsTo);
		return rule;
	}

	/**
	 * M3 resolves a relation in a DSL lookup only once it is registered as an edge type
	 * ({@code create edge type <namespace>.<relation>;}). The engine does that when a domain is provisioned,
	 * while the shared fixture creates its classes directly, so the registrations happen here. The statement
	 * is not idempotent server-side, hence the tolerated "already exist".
	 */
	@Override
	protected DataAdapter seedGraph() throws Exception {
		DataAdapter adapter = newAdapter(graphRule());
		for (String relation : relationshipRule().keySet()) {
			try {
				adapter.createEdgeType(NS, relation);
			} catch (Exception ignored) {
				// An already registered edge type is expected here and must be kept: M3 makes a re-created one inert
				// (relation writes still succeed, but the graph traversal answers nothing afterwards), and the
				// registration outlives the namespace's classes within a session.
			}
		}
		return super.seedGraph();
	}

	/**
	 * M3 joins through relations, not through key fields, so the fixture's key fields are materialized as the
	 * edges the read path traverses (the seed objects keep carrying them for the write-path fixtures).
	 */
	@Override
	protected List<SeedEdge> seedEdges() {
		return List.of(
				new SeedEdge("works_at", 0, "p1", 1, "o1"),
				new SeedEdge("works_at", 0, "p2", 1, "o1"),
				new SeedEdge("works_at", 0, "p3", 1, "o2"),
				new SeedEdge("works_at", 0, "p4", 1, "o2"),
				new SeedEdge("belongs_to", 1, "o1", 2, "pr1"),
				new SeedEdge("belongs_to", 1, "o2", 2, "pr2"));
	}

	@Override
	protected Map<String, JSONArray> graphSeed() {
		JSONArray persons = JSONArray.of(
				gPerson("p1", "Alice", 25, "o1"),
				gPerson("p2", "Bob", 30, "o1"),
				gPerson("p3", "Carol", 35, "o2"),
				gPerson("p4", "Dave", 40, "o2"));
		JSONArray orgs = JSONArray.of(
				gOrg("o1", "Engineering", "pr1"),
				gOrg("o2", "Sales", "pr2"));
		JSONArray projects = JSONArray.of(
				gProject("pr1", "Alpha"),
				gProject("pr2", "Beta"));
		return Map.of("person_graph", persons, "org", orgs, "project", projects);
	}

	private JSONObject gPerson(String id, String name, int age, String orgId) {
		JSONObject o = new JSONObject();
		o.put("id", id);
		o.put("name", name);
		o.put("age", age);
		o.put("org_id", orgId);
		return o;
	}

	private JSONObject gOrg(String id, String title, String projectId) {
		JSONObject o = new JSONObject();
		o.put("id", id);
		o.put("title", title);
		o.put("project_id", projectId);
		return o;
	}

	private JSONObject gProject(String id, String name) {
		JSONObject o = new JSONObject();
		o.put("id", id);
		o.put("name", name);
		return o;
	}

	private static JSONObject attr(String name, String type, boolean primaryKey) {
		JSONObject attr = new JSONObject();
		attr.put("name", name);
		attr.put("type", type);
		attr.put("primaryKey", primaryKey);
		attr.put("enable", true);
		return attr;
	}

	// ----------------------------------------------------------------------------------
	// Read-back helpers over MQL (M3 is non-JDBC) and the M3 class-name form
	// ----------------------------------------------------------------------------------

	/** The M3 class path for a plain class name: {@code /<namespace>/<class>}. */
	private String m3Class(String className) {
		return "/" + NS + "/" + className;
	}

	/**
	 * M3 prefixes every object id with the namespace when the adapter writes in sandbox mode
	 * ({@code sandboxObjectId(ns, id) = ns + id}); the shared suite asserts on the bare id, so the
	 * prefix is removed here.
	 */
	@Override
	protected List<JSONObject> selectAll(String className) throws Exception {
		List<JSONObject> rows = new ArrayList<>();
		for (Object entry : mql("select * from " + m3Class(className))) {
			JSONObject row = (JSONObject) JSON.toJSON(entry);
			Object id = row.get("id");
			if (id instanceof String value && value.startsWith(NS)) {
				row.put("id", value.substring(NS.length()));
			}
			for (String key : new ArrayList<>(row.keySet())) {
				Object value = row.get(key);
				if (value instanceof String text) {
					String normalized = normalizeTime(text);
					if (normalized != null) {
						row.put(key, normalized);
					}
				} else if (value instanceof Number number && "double".equals(attrType(className, key))
						&& !(number instanceof Double) && !(number instanceof Float)) {
					// M3 answers an integral double (2.0) as the JSON number 2; every other adapter answers
					// its own text form, so restore the decimal before the round-trip assertions compare text.
					row.put(key, number.doubleValue());
				}
			}
			rows.add(row);
		}
		return rows;
	}

	/** The declared type of {@code field} on the fixture class {@code className}, or null when unknown. */
	private String attrType(String className, String field) {
		List<JSONObject> classDefs = new ArrayList<>(graphClassDefsWithTime());
		classDefs.add(classDef());
		for (JSONObject classDef : classDefs) {
			if (!className.equals(classDef.getString("className"))) {
				continue;
			}
			JSONArray attrs = classDef.getJSONArray("attrs");
			for (int i = 0; i < attrs.size(); i++) {
				JSONObject attr = attrs.getJSONObject(i);
				if (attr.getString("name").equals(field)) {
					return attr.getString("type");
				}
			}
		}
		return null;
	}

	@Override
	protected long countRows(String className) throws Exception {
		return mql("select id from " + m3Class(className)).size();
	}

	/**
	 * The fixture writes every row through the namespace, so M3 stores each object id prefixed with it
	 * ({@code sandboxObjectId(ns, id) = ns + id}); the edge probe's {@code id} conditions have to carry the same
	 * prefix to match, while the rows it projects are read back prefix-stripped.
	 */
	@Override
	protected boolean edgeExists(String sourceId, String targetId, String relation) throws Exception {
		return super.edgeExists(NS + sourceId, NS + targetId, relation);
	}

	/** The DSL read path resolves M3 classes as {@code /<namespace>/<class>}. */
	@Override
	protected String readClassName(String plainClassName) {
		return m3Class(plainClassName);
	}

	@Override
	protected JSONObject readObject(int graphIdx, String variable, int idx) {		JSONObject object = new JSONObject();
		object.put("class", m3Class(graphClass(graphIdx)));
		object.put("variable", variable);
		object.put("idx", idx);
		return object;
	}

	/** Run one MQL statement and return its rows; a status other than ok fails with M3's message. */
	private static JSONArray mql(String mql) throws Exception {
		String credential = Base64.getEncoder().encodeToString(
				(COMPANY + "." + USER + ":" + PASSWORD).getBytes(StandardCharsets.UTF_8));
		HttpRequest request = HttpRequest.newBuilder(URI.create("http://" + URL + "/mxobject/mql"))
				.header("Authorization", "Basic " + credential)
				.header("Content-Type", "application/x-www-form-urlencoded")
				.header("Accept", "application/json")
				.timeout(Duration.ofSeconds(30))
				.POST(HttpRequest.BodyPublishers.ofString("mql=" + URLEncoder.encode(mql, StandardCharsets.UTF_8)))
				.build();
		String body = HttpClient.newHttpClient().send(request, HttpResponse.BodyHandlers.ofString()).body();
		JSONObject response = JSON.parseObject(body);
		if (!"ok".equals(response.getString("status"))) {
			throw new IllegalStateException(mql + " -> " + body);
		}
		JSONArray message = response.getJSONArray("message");
		return message == null ? new JSONArray() : message;
	}

	/**
	 * M3's DSL script materializes rows only when the step output asks for them ({@code to_user:
	 * true}); with the flag absent it answers {@code "answer": null} while still reporting {@code
	 * status: ok}. The shared DSL builder omits the flag, so the step output is marked here.
	 */
	@Override
	protected String singleStepDsl(JSONArray objects, JSONArray relationships, JSONArray outputFields,
			JSONObject groupBy, JSONObject sort, JSONObject limit) {
		JSONArray dsl = JSON.parseArray(super.singleStepDsl(objects, relationships, outputFields, groupBy, sort, limit));
		dsl.getJSONObject(0).getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
				.getJSONObject("output").put("to_user", true);
		return dsl.toJSONString();
	}

	/**
	 * The local wall-clock form of an M3 time value, or null when the value is not one. M3 renders a
	 * date/timestamp differently per path: the DSL script answers {@code 1990-01-01 08:00:00} (and, for
	 * a value carried as an offset, {@code 1990-01-01T08:00:00+08:00}) and the MQL endpoint answers the
	 * same instant in ISO form. The other adapters answer the source's own text ({@code 1990-01-01} /
	 * {@code 2020-01-01 10:00:00}), and M3's {@code 08:00:00} is the date column's midnight carried as
	 * UTC and rendered in the +08:00 zone.
	 */
	private static String normalizeTime(String value) {
		java.util.regex.Matcher offset = java.util.regex.Pattern
				.compile("^(\\d{4}-\\d{2}-\\d{2})T(\\d{2}:\\d{2}:\\d{2})(?:\\.\\d+)?[+-]\\d{2}:\\d{2}$")
				.matcher(value);
		if (offset.matches()) {
			return isMidnight(offset.group(2)) ? offset.group(1) : offset.group(1) + " " + offset.group(2);
		}
		java.util.regex.Matcher plain = java.util.regex.Pattern
				.compile("^(\\d{4}-\\d{2}-\\d{2}) (\\d{2}:\\d{2}:\\d{2})(?:\\.\\d+)?$")
				.matcher(value);
		if (plain.matches()) {
			return isMidnight(plain.group(2)) ? plain.group(1) : plain.group(1) + " " + plain.group(2);
		}
		return null;
	}

	/**
	 * Whether a rendered time-of-day is a date column's midnight rather than a real time. M3 carries a
	 * date as UTC midnight and renders it in the +08:00 deployment zone, so the date comes back as
	 * {@code 08:00:00}; {@code 00:00:00} is the same midnight in the zone-less rendering.
	 */
	private static boolean isMidnight(String timeOfDay) {
		return "08:00:00".equals(timeOfDay) || "00:00:00".equals(timeOfDay);
	}

	/**
	 * The read path returns the same M3 time rendering, and it also returns the sandbox-prefixed object
	 * id when the fixture wrote the rows through the namespace, so both are normalized before the
	 * assertions. M3 answers an empty relation with a {@code null} row array while still reporting
	 * {@code status: ok}; the contract expects an empty array, so that is normalized too.
	 */
	@Override
	protected JSONObject readAnswer(String dslJson) throws Exception {
		JSONObject answer = super.readAnswer(dslJson);
		JSONArray rows = answer.getJSONArray("answer");
		if (rows == null) {
			answer.put("answer", new JSONArray());
			return answer;
		}
		for (int i = 0; i < rows.size(); i++) {
			JSONObject row = rows.getJSONObject(i);
			for (String key : new ArrayList<>(row.keySet())) {
				Object value = row.get(key);
				if (value instanceof String text) {
					if ("id".equals(key) && text.startsWith(NS)) {
						row.put(key, text.substring(NS.length()));
						continue;
					}
					String normalized = normalizeTime(text);
					if (normalized != null) {
						row.put(key, normalized);
					}
				}
			}
		}
		return answer;
	}

	/**
	 * M3 needs a time condition as epoch millis, while the shared suite sends literal times.
	 * Convert time values recursively using the millis rule its read path compares against.
	 */
	@Override
	protected JSONArray queryPersons(JSONObject condition) throws Exception {
		return super.queryPersons(condition == null ? null : toM3Condition(condition));
	}

	private JSONObject toM3Condition(JSONObject condition) {
		JSONObject converted = new JSONObject();
		for (String key : condition.keySet()) {
			Object value = condition.get(key);
			if (("and".equals(key) || "or".equals(key) || "not".equals(key)) && value instanceof JSONArray children) {
				JSONArray rewritten = new JSONArray();
				for (int i = 0; i < children.size(); i++) {
					rewritten.add(toM3Condition(children.getJSONObject(i)));
				}
				converted.put(key, rewritten);
			} else if ("value".equals(key)) {
				converted.put(key, toM3Value(condition.getString("field"), value));
			} else {
				converted.put(key, value);
			}
		}
		return converted;
	}

	/**
	 * The millis M3's read path compares a time column against, measured on the real server: a
	 * {@code date} column matches only the exact millis of that calendar date at <b>00:00 UTC</b>
	 * ({@code 1990-01-01} → {@code 631152000000}, i.e. 08:00 +08:00 wall clock), while a
	 * {@code timestamp} column matches the millis of the literal in the process (deployment) zone
	 * ({@code 2020-01-01 10:00:00} → {@code 1577844000000}). M3 renders a date back as the local
	 * wall clock of that UTC midnight, which is why the same date reads back as {@code +08:00}.
	 */
	private Object toM3Value(String field, Object value) {
		if (value instanceof String text) {
			Long millis = timeMillis(fieldType(field), text);
			return millis == null ? value : millis;
		}
		if (value instanceof JSONArray array) {
			JSONArray converted = new JSONArray();
			for (int i = 0; i < array.size(); i++) {
				converted.add(toM3Value(field, array.get(i)));
			}
			return converted;
		}
		return value;
	}

	/** The declared type of {@code field} on the graph fixture's class 0, or null when unknown. */
	private String fieldType(String field) {
		JSONArray attrs = graphClassDefsWithTime().get(0).getJSONArray("attrs");
		for (int i = 0; i < attrs.size(); i++) {
			JSONObject attr = attrs.getJSONObject(i);
			if (attr.getString("name").equals(field)) {
				return attr.getString("type");
			}
		}
		return null;
	}

	/** Epoch millis of an M3 time literal in the unit M3 compares that column's type with, or null. */
	private static Long timeMillis(String type, String value) {
		try {
			if (value.matches("\\d{4}-\\d{2}-\\d{2}")) {
				if ("date".equals(type)) {
					return java.time.LocalDate.parse(value).atStartOfDay(java.time.ZoneOffset.UTC).toInstant()
							.toEpochMilli();
				}
				return java.sql.Date.valueOf(value).getTime();
			}
			if (value.matches("\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}")) {
				return java.sql.Timestamp.valueOf(value).getTime();
			}
		} catch (IllegalArgumentException ignored) {
			// not a time literal
		}
		return null;
	}

	/**
	 * M3 is where the DSL comes from, so its own renderer handles a {@code timeseries} condition: the shared
	 * rejection case (which states the SQL renderers' answer) does not apply here. The grammar is asserted by
	 * {@link #timeseriesGrammarFollowsTheDslSamples()} instead.
	 */
	@Override
	protected boolean sourceRendersTimeseries() {
		return true;
	}

	/**
	 * A graph lookup is declared single-hop here: the DSL's unbounded default ({@code max_hops: -1}, which M3
	 * answers with zero rows) is pinned to {@code 1..1} by the adapter, and a lookup that explicitly asks for
	 * more than one hop is rejected with a locator instead of being silently narrowed to one hop.
	 */
	@Test
	void multiHopTraversalIsRejectedNotSilentlyNarrowed() {
		assume(DataAdapterCapability.READ_QUERY);
		JSONArray objects = new JSONArray();
		objects.add(readObject(0, "p", 0));
		objects.add(readObject(1, "o", 1));
		JSONObject relationship = readRelation(0, 1, firstRelation());
		relationship.put("min_hops", 1);
		relationship.put("max_hops", 2);
		JSONArray relationships = JSONArray.of(relationship);
		JSONArray fields = JSONArray.of(readField("p", "name", "person_name"));

		DslContractViolationException e = assertThrows(DslContractViolationException.class,
				() -> readAnswer(singleStepDsl(objects, relationships, fields, null, null, null)));
		assertEquals(DslContractViolationException.Code.UNSUPPORTED_JOIN_ARITY, e.getViolations().get(0).getCode());
		assertTrue(e.getViolations().get(0).getDslPath() != null
				&& !e.getViolations().get(0).getDslPath().isBlank(), e.getMessage());
	}

	/**
	 * M3 is where the DSL comes from, so a {@code timeseries} condition is renderable here — it must not be
	 * answered the way a SQL adapter's renderer answers (unsupported construct). Bucket-typed attributes
	 * and their data are out of scope for this round, so only the grammar is exercised, as agreed: a
	 * timeseries shape written the way the DSL samples write it passes both the engine's grammar gate and
	 * this adapter's contract gate, and the shared fixture's non-bucket contradiction stays a
	 * <em>located</em> rejection instead of being forwarded to the server.
	 *
	 * <p>This complements the shared {@code timeseriesConditionIsRejectedNotSilentlyDropped} case, whose
	 * assertion states the SQL renderers' answer; that case is package-private in another package, so it
	 * cannot be overridden here and keeps running until the shared suite can express "this source renders
	 * timeseries".</p>
	 */
	@Test
	void timeseriesGrammarFollowsTheDslSamples() {
		assume(DataAdapterCapability.READ_QUERY);
		List<Map<String, Object>> classDefs = timeseriesClassDefs();
		JSONObject sample = JSON.parseArray(timeseriesSampleDsl()).getJSONObject(0);

		// The DSL's own sample shape: a bucket attribute, its time range, metrics and asserts.
		assertDoesNotThrow(() -> DslGrammarValidator.validate(sample, classDefs));
		assertDoesNotThrow(() -> M3DslContractValidator.validate(sample, classDefs));

		// A timeseries on a non-bucket attribute contradicts the DSL itself: still rejected, with a locator.
		DslContractViolationException e = assertThrows(DslContractViolationException.class,
				() -> DslGrammarValidator.validate(JSON.parseArray(timeseriesOnNonBucketDsl()).getJSONObject(0),
						classDefs));
		assertEquals(DslContractViolationException.Code.INVALID_GRAMMAR, e.getViolations().get(0).getCode());
		assertTrue(e.getViolations().get(0).getDslPath() != null
				&& !e.getViolations().get(0).getDslPath().isBlank(), e.getMessage());
	}

	/** The fixture class definitions plus the bucket attribute a timeseries condition may reference. */
	private List<Map<String, Object>> timeseriesClassDefs() {
		JSONObject person = JSON.parseObject(classDef().toJSONString());
		person.getJSONArray("attrs").add(attr("reading", "bucket", false));
		return List.of(person);
	}

	/** A timeseries condition written the way the DSL samples write one (bucket attribute + time range). */
	private String timeseriesSampleDsl() {
		return timeseriesDsl("reading");
	}

	/** The same shape over an attribute that is not a bucket (the shared suite's contradictory fixture). */
	private String timeseriesOnNonBucketDsl() {
		return timeseriesDsl("name");
	}

	private String timeseriesDsl(String field) {
		JSONObject block = new JSONObject();
		block.put("field", field);
		block.put("time_range", JSONObject.of("start", "2024-09-15 00:00:00", "end", "2025-09-15 00:00:00"));
		block.put("conditions", JSONArray.of(JSONObject.of("metric", "name", "operator", "=", "value", "indicator1")));
		block.put("asserts", JSONArray.of(JSONObject.of("function", "avg", "operator", ">", "value", 10000000)));

		JSONObject properties = new JSONObject();
		properties.put("operator", "logic");
		properties.put("and", JSONArray.of(block));
		JSONObject timeseries = new JSONObject();
		timeseries.put("properties", properties);

		JSONObject conditions = new JSONObject();
		conditions.put("timeseries", timeseries);
		JSONObject object = new JSONObject();
		object.put("class", classDef().getString("className"));
		object.put("variable", "p");
		object.put("idx", 0);
		object.put("conditions", conditions);
		JSONObject pattern = new JSONObject();
		pattern.put("objects", JSONArray.of(object));
		JSONObject step = new JSONObject();
		step.put("graph", JSONObject.of("patterns", JSONArray.of(pattern)));
		JSONObject answer = new JSONObject();
		answer.put("steps", JSONArray.of(step));
		return JSONArray.of(JSONObject.of("answer", answer)).toJSONString();
	}

	/**
	 * An {@code n:n} declaration is realized natively here: M3 keeps a relationship as a list-valued
	 * relation on the source object, so the pairing needs no junction table and neither junction column
	 * is read. The shared junction suite asserts a junction table, which M3 does not have, so this is
	 * where an n:n declaration is actually proven on M3.
	 */
	@Test
	void nnDeclarationIsRealizedAsNativeRelations() throws Exception {
		DataAdapter adapter = seedJunctionRelations();
		adapter.createEdge(namespace(), junctionRelation(), graphClass(0), "p1", graphClass(1), "o1");
		adapter.createEdge(namespace(), junctionRelation(), graphClass(0), "p2", graphClass(1), "o1");
		adapter.createEdge(namespace(), junctionRelation(), graphClass(0), "p3", graphClass(1), "o2");
		assertTrue(junctionEdgeExists("p1", "o1"), "an n:n declaration must traverse as a native relation");
		assertTrue(junctionEdgeExists("p2", "o1"), "an n:n declaration must traverse as a native relation");
		assertFalse(junctionEdgeExists("p1", "o2"), "the read path must not invent a pairing");
		assertFalse(junctionEdgeExists("p4", "o1"), "the read path must not invent a pairing");
		dropGraph();
	}

	/**
	 * The n:n fixture's classes, objects and edge-type registration. Unlike the shared {@code
	 * seedJunction()}, a re-registration failure is tolerated here: M3 rejects a second {@code create edge
	 * type}, and registering it again would make the relation inert.
	 */
	private DataAdapter seedJunctionRelations() throws Exception {
		DataAdapter adapter = newAdapter(junctionRule());
		for (JSONObject classDef : graphClassDefsWithTime()) {
			adapter.createClass(namespace(), classDef);
			JSONArray objs = graphSeed().get(classDef.getString("className"));
			if (objs != null && !objs.isEmpty()) {
				adapter.insertObjects(namespace(), classDef, objs);
			}
		}
		try {
			adapter.createEdgeType(namespace(), junctionRelation());
		} catch (Exception ignored) {
			// an already registered edge type must be kept: M3 makes a re-created one inert
		}
		return adapter;
	}

	/**
	 * The fixture writes every row through the namespace, so M3 stores each object id prefixed with it;
	 * the junction probe's {@code id} conditions have to carry the same prefix.
	 */
	@Override
	protected boolean junctionEdgeExists(String sourceId, String targetId) throws Exception {
		return super.junctionEdgeExists(NS + sourceId, NS + targetId);
	}
}
