package io.ontomato.dataengine.dataAdapter;

import java.nio.charset.StandardCharsets;
import java.sql.Connection;
import java.sql.Date;
import java.sql.DriverManager;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.ResultSetMetaData;
import java.sql.SQLException;
import java.sql.Statement;
import java.sql.Timestamp;
import java.sql.Types;
import java.time.LocalDate;
import java.time.LocalDateTime;
import java.time.LocalTime;
import java.time.OffsetDateTime;
import java.time.format.DateTimeFormatter;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.stream.Collectors;

import org.postgresql.util.PSQLException;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.alibaba.fastjson2.JSONWriter.Feature;
import io.ontomato.dataengine.bean.DslExecutionResult;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.dao.VectorResourceDao;
import io.ontomato.dataengine.util.ErrorText;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.util.DslUtil;
import io.ontomato.dataengine.util.HttpRequestUtil;

import lombok.extern.slf4j.Slf4j;

@Slf4j
public class PostgreAdapter extends SandboxDataAdapter {

	private DataAdapterConnection connection;
	private Map<String, Object> jsonRule;

	public PostgreAdapter(DataAdapterConnection connection, Map<String, Object> jsonRule) {
		this.connection = connection;
		this.jsonRule = jsonRule;
	}

	@Override
	public boolean supportsInterfaceReads() {
		return true;
	}

	@Override
	public Connection openConnection() throws SQLException {
		return DriverManager.getConnection(
				connection.get("url"),
				connection.get("user"),
				connection.get("password"));
	}

	@Override
	public String executeDsl(String queryJson, String sessionId, DslExecutionMode mode, List<String> generatedMqls) throws Exception {
		JSONObject dsl = JSONArray.parseArray(queryJson).getJSONObject(0);
		SqlDslChecks.requireSupported(dsl, PostgreAdapter.class);
		DslRowLimit.Tracker rowLimit = new DslRowLimit.Tracker();
		String sql = toSql(dsl, jsonRule, rowLimit);
		generatedMqls.add(sql);
		JSONArray data = querySql(sql);
		boolean truncated = rowLimit.defaulted() && data.size() > rowLimit.effectiveLimit();
		if (truncated) {
			data.remove(rowLimit.effectiveLimit()); // drop the truncation probe row
		}
		JSONArray answers = new JSONArray();
		JSONObject answer = new JSONObject();
		answer.put("answer", data);
		answer.put("mqls", generatedMqls);
		if (truncated) {
			answer.put(DslRowLimit.TRUNCATED, true);
			answer.put(DslRowLimit.ROW_LIMIT, rowLimit.effectiveLimit());
			answer.put(DslRowLimit.TRUNCATION_HINT, DslRowLimit.truncationHint(rowLimit.effectiveLimit()));
			log.warn("[" + sessionId + "] DSL result truncated at the default row limit of "
					+ rowLimit.effectiveLimit());
		}
		answers.add(answer);
		return JSON.toJSONString(answers, Feature.WriteMapNullValue);
	}

	private String toSql(JSONObject dsl, Map<String, Object> jsonRule, DslRowLimit.Tracker rowLimit) throws Exception {
		try {
			@SuppressWarnings("unchecked")
			List<Map<String, Object>> classDefs = (List<Map<String, Object>>) jsonRule.get("classDef");
			Map<String, Map<String, String>> classAttrTypeMap = new HashMap<>();
			Map<String, Set<String>> classEnableAttrsMap = new HashMap<String, Set<String>>();
			for (Map<String, Object> classDef : classDefs) {
				Map<String, String> attrTypeMap = new HashMap<>();
				Set<String> enableAttrs = new HashSet<String>();
				@SuppressWarnings("unchecked")
				List<Map<String, Object>> attrDefs = (List<Map<String, Object>>) classDef.get("attrs");
				for (Map<String, Object> attrDef : attrDefs) {
					attrTypeMap.put((String) attrDef.get("name"), (String) attrDef.get("type"));
					if (attrDef.get("enable") == null || (Boolean)attrDef.get("enable")) {
						enableAttrs.add((String) attrDef.get("name"));
					}
				}
				classAttrTypeMap.put((String) classDef.get("className"), attrTypeMap);
				classEnableAttrsMap.put((String) classDef.get("className"), enableAttrs);
			}
			for (Map<String, Object> definition : OntologyInterfaceRegistry.definitions(jsonRule)) {
				Map<String, Object> logical = OntologyInterfaceRegistry.logicalClass(definition);
				Map<String, String> attrTypeMap = new HashMap<>();
				Set<String> enableAttrs = new HashSet<>();
				for (Map<String, Object> attrDef : (List<Map<String, Object>>) logical.get("attrs")) {
					attrTypeMap.put((String) attrDef.get("name"), (String) attrDef.get("type"));
					enableAttrs.add((String) attrDef.get("name"));
				}
				classAttrTypeMap.put((String) logical.get("className"), attrTypeMap);
				classEnableAttrsMap.put((String) logical.get("className"), enableAttrs);
			}
			@SuppressWarnings("unchecked")
			Map<String, Object> relationship_rule = (Map<String, Object>) jsonRule.get("relationship_rule");

			JSONArray steps = dsl.getJSONObject("answer").getJSONArray("steps");
			JSONObject firstStep = steps.getJSONObject(0);

			JSONArray objects = firstStep.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
					.getJSONArray("objects");
			String subSelectWhere = "";
			Map<Integer, String[]> idxMap = new HashMap<>();
			Map<Integer, JSONObject> objectByIdx = new HashMap<>();
			for (int i = 0; i < objects.size(); i++) {
				JSONObject object = objects.getJSONObject(i);
				String className = object.getString("class");
				String alias = object.getString("variable");
				idxMap.put(object.getInteger("idx"), new String[] { className, alias });
				objectByIdx.put(object.getInteger("idx"), object);
				Map<String, String> attrTypeMap = classAttrTypeMap.get(className);
				String objWhere = "";
				if (object.getJSONObject("conditions") != null
						&& object.getJSONObject("conditions").getJSONObject("properties") != null) {
					objWhere = propertyConditionsSql(
							object.getJSONObject("conditions").getJSONObject("properties"),
							attrTypeMap,
							alias);
				}
				if (!"".equals(objWhere)) {
					subSelectWhere += objWhere + " and ";
				}
			}
			if (!"".equals(subSelectWhere)) {
				subSelectWhere = subSelectWhere.substring(0, subSelectWhere.length() - 5);
			}

			String subSelectFrom = "";
			JSONArray relationships = firstStep.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
					.getJSONArray("relationship");
			// This source joins key columns directly, so exactly one hop is all it can render. A wider range
			// must fail loudly: returning the one-hop answer would look like the requested result.
			KeyFieldGraphContract.requireSupported(relationships, "relationship");
			if (relationships != null && relationships.size() > 0) {
				if (usesInterfaceRelationship(jsonRule, objects, relationships)) {
					subSelectFrom = interfaceRelationshipFrom(
							jsonRule, objects, relationships, classAttrTypeMap);
				} else {
				Set<Integer> inJoinIdxs = new HashSet<>();
				Set<Integer> inJoinRelIndexes = new HashSet<>();
				List<String> innerJoinSqls = new ArrayList<>();
				List<Set<Integer>> innerJoinClassesList = new ArrayList<>();
				while (true) {
					int inJoinRelCount = inJoinRelIndexes.size();
					for (int i = 0; i < relationships.size(); i++) {
						if (!inJoinRelIndexes.contains(i)) {
							JSONObject relationship = relationships.getJSONObject(i);
							Integer fromIdx = relationship.getInteger("from");
							Integer toIdx = relationship.getInteger("to");
							String[] fromClassAlias = idxMap.get(fromIdx);
							String[] toClassAlias = idxMap.get(toIdx);
							String relationshipName = relationship.getJSONArray("type").getString(0).trim();
							OntologyRelation rel = OntologyRelation.of(relationshipName,
									relationship_rule.get(relationshipName),
									"relationship_rule[" + relationshipName + "]");
							if (!rel.usesKeyFields()) {
								throw new DslContractViolationException(
										DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
										"relationship[" + relationshipName + "]",
										"relationship [" + relationshipName + "] declares type '" + rel.kind()
												+ "', which this source cannot traverse; it stores edges as key columns");
							}
							if (rel.junction()) {
								String linkTable = junctionTableName(rel);
								String linkAlias = "__l" + i;
								// The DSL may traverse the relationship either way; the junction columns belong to
								// the ontomap's ends, so resolve which alias is which before placing them.
								boolean fromIsOntoFrom = classMatches(fromClassAlias[0], rel.fromClass());
								String ontoFromAlias = fromIsOntoFrom ? fromClassAlias[1] : toClassAlias[1];
								String ontoToAlias = fromIsOntoFrom ? toClassAlias[1] : fromClassAlias[1];
								String ontoFromClassName = fromIsOntoFrom ? fromClassAlias[0] : toClassAlias[0];
								String ontoToClassName = fromIsOntoFrom ? toClassAlias[0] : fromClassAlias[0];
								// Which end the DSL wrote first does not change what the columns mean: fromField
								// is always the column on the ontomap's from-class, linkTableFromField always the
								// junction column holding that class's key.
								String fromColumn = columnReference(ontoFromAlias, physicalIdentifier(rel.fromField()));
								String toColumn = columnReference(ontoToAlias, physicalIdentifier(rel.toField()));
								String fromLink = columnReference(linkAlias, physicalIdentifier(rel.linkTableFromField()));
								String toLink = columnReference(linkAlias, physicalIdentifier(rel.linkTableToField()));
								String junction = " inner join " + linkTable + " as " + quoteIdentifier(linkAlias) + " on ";
								String fromJunction = junction + fromColumn + " = " + fromLink;
								String toJunction = junction + toColumn + " = " + toLink;
								String joinTarget = " inner join " + physicalIdentifier(ontoToClassName)
										+ " as " + quoteIdentifier(ontoToAlias) + " on " + toLink + " = " + toColumn;
								String joinSource = " inner join " + physicalIdentifier(ontoFromClassName)
										+ " as " + quoteIdentifier(ontoFromAlias) + " on " + fromLink + " = " + fromColumn;

								boolean ontoFromInSet = inJoinIdxs.contains(fromIsOntoFrom ? fromIdx : toIdx);
								boolean ontoToInSet = inJoinIdxs.contains(fromIsOntoFrom ? toIdx : fromIdx);

								if (inJoinIdxs.isEmpty()) {
									// A logical one-hop edge is two joins here; the hop count the DSL wrote stays 1.
									innerJoinSqls.add(physicalIdentifier(ontoFromClassName) + " as " + quoteIdentifier(ontoFromAlias)
											+ fromJunction + joinTarget);
									inJoinIdxs.add(fromIdx);
									inJoinIdxs.add(toIdx);
									innerJoinClassesList.add(new HashSet<>(inJoinIdxs));
									inJoinRelIndexes.add(i);
								} else if (ontoFromInSet && !ontoToInSet) {
									innerJoinSqls.add(fromJunction + joinTarget);
									inJoinIdxs.add(fromIsOntoFrom ? toIdx : fromIdx);
									innerJoinClassesList.add(new HashSet<>(inJoinIdxs));
									inJoinRelIndexes.add(i);
								} else if (!ontoFromInSet && ontoToInSet) {
									innerJoinSqls.add(toJunction + joinSource);
									inJoinIdxs.add(fromIsOntoFrom ? fromIdx : toIdx);
									innerJoinClassesList.add(new HashSet<>(inJoinIdxs));
									inJoinRelIndexes.add(i);
								} else if (ontoFromInSet && ontoToInSet) {
									// Both ends are already joined: require a junction row between them without
									// introducing either class a second time.
									Integer groupIndex = null;
									for (int j = 0; j < innerJoinClassesList.size(); j++) {
										Set<Integer> group = innerJoinClassesList.get(j);
										if (group.contains(fromIdx) && group.contains(toIdx)) {
											groupIndex = j;
											break;
										}
									}
									if (groupIndex == null) {
										groupIndex = 0;
									}
									innerJoinSqls.set(groupIndex, innerJoinSqls.get(groupIndex)
											+ fromJunction + " and " + toLink + " = " + toColumn);
									inJoinRelIndexes.add(i);
								}
								continue;
							}
							String fromTable = objectFrom(
									jsonRule,
									fromClassAlias[0],
									fromClassAlias[1],
									rowPermissions(objectByIdx.get(fromIdx)),
									classAttrTypeMap);
							String toTable = objectFrom(
									jsonRule,
									toClassAlias[0],
									toClassAlias[1],
									rowPermissions(objectByIdx.get(toIdx)),
									classAttrTypeMap);
							String joinCondition = columnReference(fromClassAlias[1], physicalIdentifier(rel.fromField()))
									+ " = " + columnReference(toClassAlias[1], physicalIdentifier(rel.toField()));
							if (inJoinIdxs.isEmpty()) {
								innerJoinSqls.add(fromTable + " inner join " + toTable + " on " + joinCondition);
								inJoinIdxs.add(fromIdx);
								inJoinIdxs.add(toIdx);
								Set<Integer> innerJoinClasses = new HashSet<>(inJoinIdxs);
								innerJoinClassesList.add(innerJoinClasses);
								inJoinRelIndexes.add(i);
							} else if (inJoinIdxs.contains(fromIdx) && !inJoinIdxs.contains(toIdx)) {
								innerJoinSqls.add("inner join " + toTable + " on " + joinCondition);
								inJoinIdxs.add(toIdx);
								Set<Integer> innerJoinClasses = new HashSet<>(inJoinIdxs);
								innerJoinClassesList.add(innerJoinClasses);
								inJoinRelIndexes.add(i);
							} else if (!inJoinIdxs.contains(fromIdx) && inJoinIdxs.contains(toIdx)) {
								innerJoinSqls.add("inner join " + fromTable + " on " + joinCondition);
								inJoinIdxs.add(fromIdx);
								Set<Integer> innerJoinClasses = new HashSet<>(inJoinIdxs);
								innerJoinClassesList.add(innerJoinClasses);
								inJoinRelIndexes.add(i);
							} else if (inJoinIdxs.contains(fromIdx) && inJoinIdxs.contains(toIdx)) {
								Integer innerJoinSqlIndex = null;
								for (int j = 0; j < innerJoinClassesList.size(); j++) {
									Set<Integer> innerJoinClasses = innerJoinClassesList.get(j);
									if (innerJoinClasses.contains(fromIdx) && innerJoinClasses.contains(toIdx)) {
										innerJoinSqlIndex = j;
										break;
									}
								}
								innerJoinSqls.set(innerJoinSqlIndex,
										innerJoinSqls.get(innerJoinSqlIndex) + " and " + joinCondition);
								inJoinRelIndexes.add(i);
							}
						}
					}
					if (inJoinRelIndexes.size() == relationships.size()
							|| inJoinRelIndexes.size() == inJoinRelCount) {
						break;
					}
				}
				for (String innerJoinSql : innerJoinSqls) {
					subSelectFrom += innerJoinSql + "\n";
				}
				}
			} else {
				JSONObject object = objects.getJSONObject(0);
				subSelectFrom = objectFrom(
						jsonRule,
						object.getString("class"),
						object.getString("variable"),
						rowPermissions(object),
						classAttrTypeMap);
			}

			String subSelectSelect = "";
			JSONArray outputFields = firstStep.getJSONObject("output").getJSONArray("fields");
			Map<String, String> classByVariable = new HashMap<>();
			for (String[] classAndAlias : idxMap.values()) {
				classByVariable.put(classAndAlias[1], classAndAlias[0]);
			}
			Set<String> groupedFields = new HashSet<>();
			JSONObject groupBy = firstStep.getJSONObject("output").getJSONObject("group_by");
			if (groupBy != null && groupBy.getJSONArray("fields") != null) {
				for (Object value : groupBy.getJSONArray("fields")) {
					JSONObject grouped = (JSONObject) value;
					groupedFields.add(grouped.getString("variable") + "\0" + grouped.getString("field"));
				}
			}
			boolean hadDistinct = false;
			for (int i = 0; i < outputFields.size(); i++) {
				JSONObject field = outputFields.getJSONObject(i);
				String variable = field.getString("variable");
				String fieldName = field.getString("field");
				String function = field.getString("function");
				boolean distinct = field.getBooleanValue("distinct");
				String sourceClass = classByVariable.get(variable);
				String columnName = fieldName;
				if ((function == null || function.isBlank())
						&& !groupedFields.contains(variable + "\0" + fieldName)
						&& !fieldName.startsWith("__ontomato_")
						&& isInterfaceAttribute(jsonRule, sourceClass, fieldName)) {
					columnName = OntologyInterfaceRegistry.INTERFACE_DETAIL_PREFIX + fieldName;
				}
				String column = columnReference(variable, physicalIdentifier(columnName));
				String colSql;
				if (function != null && !function.isBlank()) {
					colSql = function + "(" + (distinct ? "distinct " : "") + column + ")";
				} else if (distinct && !hadDistinct) {
					colSql = "distinct " + column;
					hadDistinct = true;
				} else {
					colSql = column;
				}
				colSql += " as " + quoteIdentifier(field.getString("as"));
				subSelectSelect += colSql + (i == outputFields.size() - 1 ? "" : ",");
			}

			String subSelectSql = "select \n"
					+ "    " + subSelectSelect + "\n"
					+ "from \n"
					+ "    " + subSelectFrom + "\n"
					+ ("".equals(subSelectWhere) ? "" : "where\n    " + subSelectWhere);

			if (steps.size() == 1) {
				subSelectSql = appendGroupByHaving(firstStep, subSelectSql, null);
				subSelectSql = appendOrderBy(firstStep, subSelectSql, null);
				subSelectSql = appendLimit(firstStep, subSelectSql, rowLimit);
				return subSelectSql;
			} else {
				JSONObject secondStep = steps.getJSONObject(1);
				String tmpClassAs = secondStep.getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
						.getJSONArray("objects").getJSONObject(0).getString("variable");
				JSONArray secondOutputFields = secondStep.getJSONObject("output").getJSONArray("fields");
				String select = "";
				hadDistinct = false;
				for (int i = 0; i < secondOutputFields.size(); i++) {
					JSONObject field = secondOutputFields.getJSONObject(i);
					String colSql = "";
					String expr = field.getString("expr");
					if (expr != null && !expr.isBlank()) {
						// The grammar gate restricts expr to arithmetic over the temporary table's fields.
						colSql = expr;
					} else {
						String column = columnReference(tmpClassAs, quoteIdentifier(field.getString("field")));
						String function = field.getString("function");
						boolean distinct = field.getBooleanValue("distinct");
						if (function != null && !function.isBlank()) {
							colSql = function + "(" + (distinct ? "distinct " : "") + column + ")";
						} else if (distinct && !hadDistinct) {
							colSql = "distinct " + column;
							hadDistinct = true;
						} else {
							colSql = column;
						}
					}
					colSql += " as " + quoteIdentifier(field.getString("as"));
					select += colSql + (i == secondOutputFields.size() - 1 ? "" : ",");
				}
				String sql = "select\n"
						+ "    " + select + "\n"
						+ "from (\n"
						+ subSelectSql + "\n"
						+ ") as " + quoteIdentifier(tmpClassAs);

				sql = appendGroupByHaving(secondStep, sql, tmpClassAs);
				sql = appendOrderBy(secondStep, sql, tmpClassAs);
				sql = appendLimit(secondStep, sql, rowLimit);
				return sql;
			}
		} catch (DslContractViolationException e) {
			// located + actionable: let it through unchanged
			log.warn(e.getMessage());
			throw e;
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			throw new Exception("Failed to convert DSL to SQL");
		}
	}

	private String appendGroupByHaving(JSONObject step, String sql, String tmpClassAs) {
		if (step.getJSONObject("output").getJSONObject("group_by") == null) {
			return sql;
		}
		JSONObject groupBy = step.getJSONObject("output").getJSONObject("group_by");
		if (groupBy.getJSONArray("fields") != null && groupBy.getJSONArray("fields").size() > 0) {
			sql += "\ngroup by\n    ";
			for (int i = 0; i < groupBy.getJSONArray("fields").size(); i++) {
				JSONObject field = groupBy.getJSONArray("fields").getJSONObject(i);
				if (tmpClassAs != null) {
					sql += columnReference(tmpClassAs, quoteIdentifier(field.getString("field")));
				} else {
					sql += columnReference(field.getString("variable"), physicalIdentifier(field.getString("field")));
				}
				sql += (i == groupBy.getJSONArray("fields").size() - 1 ? "" : ",");
			}
			if (groupBy.getJSONArray("having") != null && groupBy.getJSONArray("having").size() > 0) {
				sql += "\nhaving\n    ";
				for (int i = 0; i < groupBy.getJSONArray("having").size(); i++) {
					JSONObject havingCond = groupBy.getJSONArray("having").getJSONObject(i);
					String ref = tmpClassAs != null
							? columnReference(tmpClassAs, quoteIdentifier(havingCond.getString("field")))
							: (havingCond.getBoolean("distinct") != null && havingCond.getBoolean("distinct")
									? "distinct "
									: "")
									+ columnReference(havingCond.getString("variable"), physicalIdentifier(havingCond.getString("field")));
					sql += havingCond.getString("function") + "(" + ref
							+ ") " + havingCond.getString("operator") + " " + havingCond.get("value")
							+ (i == groupBy.getJSONArray("having").size() - 1 ? "" : " and ");
				}
			}
		}
		return sql;
	}

	private String appendOrderBy(JSONObject step, String sql, String tmpClassAs) {
		JSONObject output = step.getJSONObject("output");
		JSONObject orderBy = output.getJSONObject("sort");
		if (orderBy == null) {
			return sql;
		}
		JSONArray fields = output.getJSONArray("fields");
		if (orderBy.getJSONArray("fields") != null && orderBy.getJSONArray("fields").size() > 0) {
			sql += "\norder by\n    ";
			for (int i = 0; i < orderBy.getJSONArray("fields").size(); i++) {
				JSONObject order = orderBy.getJSONArray("fields").getJSONObject(i);
				String variable = order.getString("variable");
				String field = order.getString("field");
				boolean outputAlias = fields.stream().anyMatch(projection -> field.equals(((JSONObject) projection).getString("as")));
				sql += (variable == null || outputAlias ? quoteIdentifier(field)
						: columnReference(variable, tmpClassAs == null ? physicalIdentifier(field) : quoteIdentifier(field))) + " "
						+ ("desc".equals(order.getString("order")) ? "desc" : "")
						+ (i == orderBy.getJSONArray("fields").size() - 1 ? "" : ",");
			}
		}
		return sql;
	}

	private String appendLimit(JSONObject step, String sql, DslRowLimit.Tracker rowLimit) {
		JSONObject limit = step.getJSONObject("output").getJSONObject("limit");
		if (limit == null) {
			// An omitted limit means "apply the engine default", never an unbounded read. Fetch one
			// extra row so a real truncation is detected without a count(*) pass.
			int cap = DslRowLimit.defaultRowLimit();
			rowLimit.terminalLimit(cap, true);
			return sql + "\nlimit " + (cap + 1);
		}
		Integer offset = limit.getInteger("offset");
		if (offset == null) {
			offset = 0;
		}
		sql += "\nlimit " + limit.getInteger("count") + " offset " + offset;
		rowLimit.terminalLimit(limit.getInteger("count"), false);
		return sql;
	}

	private String propertyConditionsSql(
			JSONObject condition, Map<String, String> attrTypeMap, String alias) {
		StringBuilder sql = new StringBuilder();
		appendPropertyCondition(condition, attrTypeMap, alias, sql);
		return sql.toString();
	}

	private void appendPropertyCondition(
			JSONObject condition,
			Map<String, String> attrTypeMap,
			String alias,
			StringBuilder sql) {
		if (condition == null) return;
		if (condition.getJSONArray("and") != null && !condition.getJSONArray("and").isEmpty()) {
			appendLogicalCondition(condition.getJSONArray("and"), " and ", attrTypeMap, alias, sql);
			return;
		}
		if (condition.getJSONArray("or") != null && !condition.getJSONArray("or").isEmpty()) {
			appendLogicalCondition(condition.getJSONArray("or"), " or ", attrTypeMap, alias, sql);
			return;
		}
		if (condition.getJSONArray("not") != null && !condition.getJSONArray("not").isEmpty()) {
			sql.append("(not (");
			appendPropertyCondition(DslGrammarValidator.negated(condition), attrTypeMap, alias, sql);
			sql.append("))");
			return;
		}
		String attr = condition.getString("field");
		if (attr == null || attr.isBlank()) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.INVALID_GRAMMAR,
					"conditions.properties",
					"property condition requires a non-empty field and operator");
		}
		String type = attrTypeMap.get(attr);
		String column = columnReference(alias, physicalIdentifier(attr));
		String sqlCondition = null;
		String operator = condition.getString("operator");
		Object rawValue = condition.get("value");
		if ("=".equals(operator) || "!=".equals(operator)) {
			if ("varchar".equals(type) || "text".equals(type)) {
				sqlCondition = column + " " + operator + " '" + Objects.toString(rawValue, "").replace("'", "''") + "'";
			} else if ("int".equals(type) || "long".equals(type) || "float".equals(type) || "double".equals(type)) {
				sqlCondition = column + " " + operator + " " + rawValue;
			} else if ("boolean".equals(type)) {
				sqlCondition = column + " " + operator + " " + booleanLiteral(rawValue);
			} else if ("date".equals(type) || "timestamp".equals(type) || "datetime".equals(type)) {
				sqlCondition = column + " " + operator + " " + timeLiteral(rawValue);
			}
		} else if ("like".equals(operator) && LikePattern.escaped(condition)) {
			if ("varchar".equals(type) || "text".equals(type)) {
				String pattern = LikePattern.of(condition, true).sql("").replace("'", "''");
				sqlCondition = column + " like '" + pattern + "' escape '!'";
			}
		} else if ("like".equals(operator) || "not like".equals(operator)) {
			if ("varchar".equals(type) || "text".equals(type)) {
				String value = Objects.toString(rawValue, "").replace("'", "''").trim();
				if (!value.startsWith("%") && !value.endsWith("%")) value = "%" + value + "%";
				sqlCondition = column + " " + operator + " '" + value + "'";
			}
		} else if (">".equals(operator) || ">=".equals(operator) || "<=".equals(operator)
				|| "<".equals(operator)) {
			if ("int".equals(type) || "long".equals(type) || "float".equals(type) || "double".equals(type)) {
				sqlCondition = column + " " + operator + " " + rawValue;
			} else if ("date".equals(type) || "timestamp".equals(type) || "datetime".equals(type)) {
				sqlCondition = column + " " + operator + " " + timeLiteral(rawValue);
			} else if ("varchar".equals(type)) {
				sqlCondition = column + " " + operator + " '"
						+ Objects.toString(rawValue, "").replace("'", "''") + "'";
			}
		} else if ("between".equals(operator)) {
			JSONArray value = condition.getJSONArray("value");
			if ("int".equals(type) || "long".equals(type) || "float".equals(type) || "double".equals(type)) {
				sqlCondition = "(" + column + " >= " + value.get(0)
						+ " and " + column + " <= " + value.get(1) + ")";
			} else if ("date".equals(type) || "timestamp".equals(type) || "datetime".equals(type)) {
				sqlCondition = "(" + column + " >= " + timeLiteral(value.get(0))
						+ " and " + column + " <= " + timeLiteral(value.get(1)) + ")";
			} else if ("varchar".equals(type)) {
				sqlCondition = "(" + column + " >= '" + value.get(0).toString().replace("'", "''")
						+ "' and " + column + " <= '" + value.get(1).toString().replace("'", "''") + "')";
			}
		} else if ("in".equals(operator)) {
			JSONArray value = condition.getJSONArray("value");
			List<String> literals = new ArrayList<>();
			if ("varchar".equals(type) || "text".equals(type)) {
				for (Object item : value) literals.add("'" + Objects.toString(item, "").replace("'", "''") + "'");
			} else if ("int".equals(type) || "long".equals(type) || "float".equals(type) || "double".equals(type)) {
				for (Object item : value) literals.add(Objects.toString(item));
			} else if ("boolean".equals(type)) {
				for (Object item : value) literals.add(booleanLiteral(item));
			} else if ("date".equals(type) || "timestamp".equals(type) || "datetime".equals(type)) {
				for (Object item : value) literals.add(timeLiteral(item));
			}
			if (!literals.isEmpty()) sqlCondition = column + " in (" + String.join(", ", literals) + ")";
		} else if ("is".equals(operator) || "is not".equals(operator)) {
			sqlCondition = column + " " + operator + " null";
		}
		if (sqlCondition == null) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_OPERATOR_FOR_TYPE,
					"conditions.properties",
					"operator '" + operator + "' on field '" + attr + "' of type '" + type
							+ "' is not supported by " + getClass().getSimpleName());
		}
		sql.append(sqlCondition);
	}

	private void appendLogicalCondition(
			JSONArray conditions,
			String separator,
			Map<String, String> attrTypeMap,
			String alias,
			StringBuilder sql) {
		sql.append("(");
		for (int i = 0; i < conditions.size(); i++) {
			if (i > 0) sql.append(separator);
			JSONObject child = conditions.getJSONObject(i);
			if (child == null) {
				throw new DslContractViolationException(
						DslContractViolationException.Code.INVALID_GRAMMAR,
						"conditions.properties",
						"Logical condition entries must be objects");
			}
			appendPropertyCondition(child, attrTypeMap, alias, sql);
		}
		sql.append(")");
	}

	private boolean usesInterfaceRelationship(
			Map<String, Object> jsonRule, JSONArray objects, JSONArray relationships) {
		if (jsonRule.get(OntologyInterfaceRegistry.INTERFACE_DEFS) == null) return false;
		Map<Integer, String> classes = new HashMap<>();
		for (Object value : objects) {
			JSONObject object = (JSONObject) value;
			classes.put(object.getInteger("idx"), object.getString("class"));
		}
		for (Object value : relationships) {
			JSONObject relationship = (JSONObject) value;
			if (OntologyInterfaceRegistry.isInterface(jsonRule, classes.get(relationship.getInteger("from")))
					|| OntologyInterfaceRegistry.isInterface(jsonRule, classes.get(relationship.getInteger("to")))) {
				return true;
			}
		}
		return false;
	}

	@SuppressWarnings("unchecked")
	private String interfaceRelationshipFrom(
			Map<String, Object> jsonRule,
			JSONArray objects,
			JSONArray relationships,
			Map<String, Map<String, String>> classAttrTypeMap) {
		Map<Integer, JSONObject> objectByIdx = new HashMap<>();
		for (Object value : objects) {
			JSONObject object = (JSONObject) value;
			objectByIdx.put(object.getInteger("idx"), object);
		}
		List<JSONObject> orderedObjects = new ArrayList<>();
		for (Object value : objects) orderedObjects.add((JSONObject) value);
		if (orderedObjects.isEmpty()) {
			throw new DslContractViolationException(
				DslContractViolationException.Code.INVALID_GRAMMAR,
				"objects",
				"An Interface graph pattern requires at least one object");
		}
		JSONObject firstObject = orderedObjects.get(0);
		StringBuilder sql = new StringBuilder(identityObjectFrom(
				jsonRule,
				firstObject.getString("class"),
				firstObject.getString("variable"),
				rowPermissions(firstObject),
				classAttrTypeMap));
		for (int i = 1; i < orderedObjects.size(); i++) {
			JSONObject object = orderedObjects.get(i);
			sql.append(" inner join ")
					.append(identityObjectFrom(
							jsonRule,
							object.getString("class"),
							object.getString("variable"),
							rowPermissions(object),
							classAttrTypeMap))
					.append(" on 1=1");
		}
		for (int i = 0; i < relationships.size(); i++) {
			JSONObject relationship = relationships.getJSONObject(i);
			JSONObject fromObject = objectByIdx.get(relationship.getInteger("from"));
			JSONObject toObject = objectByIdx.get(relationship.getInteger("to"));
			if (fromObject == null || toObject == null) {
				throw new DslContractViolationException(
						DslContractViolationException.Code.INVALID_GRAMMAR,
						"relationship[" + i + "]",
						"Relationship endpoints must identify graph objects");
			}
			String virtual = "__if_rel_" + i;
			sql.append(" inner join ")
					.append(interfaceRelationshipEdgeSql(jsonRule, fromObject, toObject, relationship, i))
					.append(" as ").append(quoteIdentifier(virtual))
					.append(" on ")
					.append(columnReference(fromObject.getString("variable"), quoteIdentifier("__ontomato_class")))
					.append(" = ").append(columnReference(virtual, quoteIdentifier("__from_class")))
					.append(" and ")
					.append(columnReference(fromObject.getString("variable"), quoteIdentifier("__ontomato_key")))
					.append(" = ").append(columnReference(virtual, quoteIdentifier("__from_key")))
					.append(" and ")
					.append(columnReference(toObject.getString("variable"), quoteIdentifier("__ontomato_class")))
					.append(" = ").append(columnReference(virtual, quoteIdentifier("__to_class")))
					.append(" and ")
					.append(columnReference(toObject.getString("variable"), quoteIdentifier("__ontomato_key")))
					.append(" = ").append(columnReference(virtual, quoteIdentifier("__to_key")));
		}
		return sql.toString();
	}

	@SuppressWarnings("unchecked")
	private String interfaceRelationshipEdgeSql(
			Map<String, Object> jsonRule,
			JSONObject fromObject,
			JSONObject toObject,
			JSONObject relationship,
			int relationshipIndex) {
		String fromClass = fromObject.getString("class");
		String toClass = toObject.getString("class");
		Map<String, Object> sourceDefinition = OntologyInterfaceRegistry.definition(jsonRule, fromClass);
		if (sourceDefinition == null) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					"relationship",
					"Interface relationships must be declared on the source Interface");
		}
		Map<String, Object> concreteRelationships = (Map<String, Object>) jsonRule.get("relationship_rule");
		List<String> branches = new ArrayList<>();
		JSONArray contractNames = relationship.getJSONArray("type");
		for (Object contractValue : contractNames) {
			String contractName = contractValue.toString();
			if (OntologyInterfaceRegistry.relationshipContract(sourceDefinition, contractName) == null) {
				throw new DslContractViolationException(
						DslContractViolationException.Code.INVALID_GRAMMAR,
						"relationship.type",
						"Unknown Interface relationship [" + contractName + "] on " + fromClass);
			}
			for (Map<String, Object> implementation :
					OntologyInterfaceRegistry.implementations(jsonRule, fromClass)) {
				Map<String, Object> mapping =
						OntologyInterfaceRegistry.relationshipMapping(implementation, contractName);
				if (mapping == null) continue;
				String concreteFrom = (String) implementation.get("className");
				String concreteTo = (String) mapping.get("targetClass");
				String relationName = (String) mapping.get("relation");
				Object raw = concreteRelationships.get(relationName);
				if (raw == null) {
					throw new IllegalStateException("Mapped Interface relationship is missing: " + relationName);
				}
				OntologyRelation relation = OntologyRelation.of(
						relationName, raw, "relationship_rule[" + relationName + "]");
				if (!relation.usesKeyFields()) {
					throw new DslContractViolationException(
							DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
							"relationship[" + relationName + "]",
							"Interface relationship [" + relationName + "] cannot be traversed by this source");
				}
				String fromAlias = "__if_from_" + relationshipIndex + "_" + branches.size();
				String toAlias = "__if_to_" + relationshipIndex + "_" + branches.size();
				String fromTable = physicalIdentifier(concreteFrom) + " as " + quoteIdentifier(fromAlias);
				String toTable = physicalIdentifier(concreteTo) + " as " + quoteIdentifier(toAlias);
				String select = "select " + sqlLiteral(concreteFrom) + " as "
						+ quoteIdentifier("__from_class") + ", "
						+ columnReference(fromAlias, physicalIdentifier(DslUtil.getPrimaryKey(
								classDefinition(jsonRule, concreteFrom))))
						+ " as " + quoteIdentifier("__from_key") + ", "
						+ sqlLiteral(concreteTo) + " as " + quoteIdentifier("__to_class") + ", "
						+ columnReference(toAlias, physicalIdentifier(DslUtil.getPrimaryKey(
								classDefinition(jsonRule, concreteTo))))
						+ " as " + quoteIdentifier("__to_key");
				String from;
				if (relation.junction()) {
					String linkAlias = "__if_link_" + relationshipIndex + "_" + branches.size();
					from = fromTable
							+ " inner join " + junctionTableName(relation) + " as " + quoteIdentifier(linkAlias)
							+ " on " + columnReference(fromAlias, physicalIdentifier(relation.fromField()))
							+ " = " + columnReference(linkAlias, physicalIdentifier(relation.linkTableFromField()))
							+ " inner join " + toTable
							+ " on " + columnReference(toAlias, physicalIdentifier(relation.toField()))
							+ " = " + columnReference(linkAlias, physicalIdentifier(relation.linkTableToField()));
				} else {
					from = fromTable + " inner join " + toTable
							+ " on " + columnReference(fromAlias, physicalIdentifier(relation.fromField()))
							+ " = " + columnReference(toAlias, physicalIdentifier(relation.toField()));
				}
				branches.add(select + " from " + from);
			}
		}
		if (branches.isEmpty()) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					"relationship",
					"No concrete relationships satisfy Interface relationship on " + fromClass);
		}
		return "(\n" + String.join("\nunion all\n", branches) + "\n)";
	}

	@SuppressWarnings("unchecked")
	private Map<String, Object> classDefinition(Map<String, Object> jsonRule, String className) {
		for (Map<String, Object> definition : (List<Map<String, Object>>) jsonRule.get("classDef")) {
			if (className.equals(definition.get("className"))) return definition;
		}
		throw new IllegalStateException("Unknown ontology class: " + className);
	}

	private String identityObjectFrom(
			Map<String, Object> jsonRule,
			String className,
			String alias,
			JSONObject rowPermissions,
			Map<String, Map<String, String>> classAttrTypeMap) {
		if (OntologyInterfaceRegistry.isInterface(jsonRule, className)) {
			return objectFrom(jsonRule, className, alias, rowPermissions, classAttrTypeMap);
		}
		Map<String, Object> classDef = classDefinition(jsonRule, className);
		return "(select " + sqlLiteral(className) + " as " + quoteIdentifier("__ontomato_class") + ", "
				+ physicalIdentifier(DslUtil.getPrimaryKey(classDef)) + " as " + quoteIdentifier("__ontomato_key")
				+ ", source_table.* from " + physicalIdentifier(className) + " as source_table) as "
				+ quoteIdentifier(alias);
	}

	@SuppressWarnings("unchecked")
	private String objectFrom(
			Map<String, Object> jsonRule,
			String className,
			String alias,
			JSONObject rowPermissions,
			Map<String, Map<String, String>> classAttrTypeMap) {
		Map<String, Object> definition = OntologyInterfaceRegistry.definition(jsonRule, className);
		if (definition == null) {
			return physicalIdentifier(className) + " as " + quoteIdentifier(alias);
		}
		List<Map<String, Object>> implementations =
				OntologyInterfaceRegistry.implementations(jsonRule, className);
		if (implementations.isEmpty()) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					"objects[" + alias + "].class",
					"Interface [" + className + "] has no readable implementations");
		}
		Map<String, Map<String, Object>> classes = new HashMap<>();
		for (Map<String, Object> classDef : (List<Map<String, Object>>) jsonRule.get("classDef")) {
			classes.put((String) classDef.get("className"), classDef);
		}
		List<String> branches = new ArrayList<>();
		int branchIndex = 0;
		for (Map<String, Object> implementation : implementations) {
			String concreteClass = (String) implementation.get("className");
			Map<String, Object> classDef = classes.get(concreteClass);
			if (classDef == null) {
				throw new IllegalStateException("Interface implementation class is missing: " + concreteClass);
			}
			String branchAlias = "__if_impl_" + branchIndex++;
			Map<String, Object> mappings = implementation.get("attributes") instanceof Map<?, ?> map
					? (Map<String, Object>) map : Map.of();
			boolean hasDetailMetadata = implementation.containsKey(
					OntologyInterfaceRegistry.INTERFACE_DETAIL_ATTRIBUTES);
			Set<String> detailAttributes = implementation.get(
					OntologyInterfaceRegistry.INTERFACE_DETAIL_ATTRIBUTES) instanceof List<?> values
					? values.stream().map(Objects::toString).collect(Collectors.toSet()) : Set.of();
			List<String> columns = new ArrayList<>();
			columns.add(sqlLiteral(className) + " as " + quoteIdentifier("__ontomato_interface"));
			columns.add(sqlLiteral(concreteClass) + " as " + quoteIdentifier("__ontomato_class"));
			columns.add(columnReference(
					branchAlias, physicalIdentifier(DslUtil.getPrimaryKey(classDef)))
					+ " as " + quoteIdentifier("__ontomato_key"));
			for (Object value : (List<?>) definition.getOrDefault("attrs", List.of())) {
				Map<String, Object> attr = (Map<String, Object>) value;
				String interfaceAttr = (String) attr.get("name");
				Object mapped = mappings.get(interfaceAttr);
				String expression = mapped == null
						? "null"
						: columnReference(branchAlias, physicalIdentifier(mapped.toString()));
				columns.add(expression + " as " + quoteIdentifier(interfaceAttr));
				boolean detailVisible = !hasDetailMetadata || detailAttributes.contains(interfaceAttr);
				columns.add((detailVisible ? expression : "null") + " as "
						+ quoteIdentifier(OntologyInterfaceRegistry.INTERFACE_DETAIL_PREFIX + interfaceAttr));
			}
			String branch = "select " + String.join(", ", columns)
					+ " from " + physicalIdentifier(concreteClass) + " as " + quoteIdentifier(branchAlias);
			JSONObject branchRule = rowPermissions == null ? null : rowPermissions.getJSONObject(concreteClass);
			if (branchRule != null) {
				branch += " where " + propertyConditionsSql(
						branchRule, classAttrTypeMap.get(concreteClass), branchAlias);
			}
			branches.add(branch);
		}
		return "(\n" + String.join("\nunion all\n", branches) + "\n) as " + quoteIdentifier(alias);
	}

	private static JSONObject rowPermissions(JSONObject object) {
		JSONObject conditions = object == null ? null : object.getJSONObject("conditions");
		if (conditions == null) return null;
		Object raw = conditions.get(OntologyInterfaceRegistry.INTERFACE_ROW_PERMISSIONS);
		if (raw instanceof JSONObject json) return json;
		return raw instanceof Map<?, ?> map ? JSONObject.from(map) : null;
	}

	private static String sqlLiteral(String value) {
		return "'" + value.replace("'", "''") + "'";
	}

	private static boolean isInterfaceAttribute(
			Map<String, Object> jsonRule, String className, String fieldName) {
		Map<String, Object> definition = OntologyInterfaceRegistry.definition(jsonRule, className);
		if (definition == null || !(definition.get("attrs") instanceof List<?> attrs)) return false;
		for (Object value : attrs) {
			if (value instanceof Map<?, ?> attr && fieldName.equals(attr.get("name"))) return true;
		}
		return false;
	}

	@Override
	public String getSampleDataFileName(String sampleDataDirName, String className) {
		return "conf/" + sampleDataDirName + "/" + className + ".json";
	}

	@Override
	public String querySampleDataByClassName(String className, List<String> attrs) {
		try {
			String select = "";
			for (int i = 0; i < attrs.size(); i++) {
				select += physicalIdentifier(attrs.get(i));
				if (i < attrs.size() - 1) {
					select += ", ";
				}
			}
			String sql = "select " + select + " from " + physicalIdentifier(className) + " limit 1";
			JSONArray data = querySql(sql);
			if (data.size() > 0) {
				JSONObject datum = data.getJSONObject(0);
				Set<String> keys = datum.keySet();
				for (String key : keys) {
					Object value = datum.get(key);
					if (value != null && value instanceof String) {
						String str = (String) value;
						if (str.length() > 100) {
							datum.put(key, str.substring(0, 100) + "...");
						}
					}
				}
				return datum.toString();
			} else {
				return className + " class has no data";
			}
		} catch (Exception e) {
			log.error(e.getMessage(), e);
			return "Failed to get sample data for class [" + className + "]";
		}
	}

	private JSONArray querySql(String sql) throws Exception {
		Connection conn = null;
		PreparedStatement pst = null;
		ResultSet rs = null;
		try {
			JSONArray rows = new JSONArray();
			conn = openConnection();
			pst = conn.prepareStatement(sql);
			rs = pst.executeQuery();
			ResultSetMetaData meta = rs.getMetaData();
			while (rs.next()) {
				JSONObject row = new JSONObject();
				for (int i = 1; i <= meta.getColumnCount(); i++) {
					String label = meta.getColumnLabel(i);
					if (isTemporalColumn(meta.getColumnType(i))) {
						// Return the source's own text: a tz-aware column keeps its offset and a naive one keeps its wall clock.
						row.put(label, temporalValue(rs, i, meta.getColumnType(i)));
					} else {
						row.put(label, rs.getObject(i));
					}
				}
				rows.add(row);
			}
			return rows;
		} catch (Exception e) {
			throw e;
		} finally {
			if (rs != null) {
				try { rs.close(); } catch (Exception e) { log.error(e.getMessage(), e); }
			}
			if (pst != null) {
				try { pst.close(); } catch (Exception e) { log.error(e.getMessage(), e); }
			}
			if (conn != null) {
				try { conn.close(); } catch (Exception e) { log.error(e.getMessage(), e); }
			}
		}
	}

	@Override
	public void validatePrimaryKeyName(String attrName) throws Exception {
	}

	private static final java.util.regex.Pattern UNQUOTED_IDENTIFIER =
			java.util.regex.Pattern.compile("[A-Za-z_\\x80-\\x{10FFFF}][A-Za-z_0-9$\\x80-\\x{10FFFF}]*");

	// Keep PostgreSQL's legacy ASCII folding for names that could have been created unquoted.
	private static String physicalName(String name) {
		if (!UNQUOTED_IDENTIFIER.matcher(name).matches()) return name;
		StringBuilder folded = new StringBuilder(name.length());
		for (int i = 0; i < name.length(); i++) {
			char c = name.charAt(i);
			folded.append(c >= 'A' && c <= 'Z' ? (char) (c + 'a' - 'A') : c);
		}
		return folded.toString();
	}

	private static String quoteIdentifier(String name) {
		if (name.isEmpty() || name.indexOf(0) >= 0) {
			throw new IllegalArgumentException("PostgreSQL identifiers must be nonempty and cannot contain NUL");
		}
		int bytes = name.getBytes(StandardCharsets.UTF_8).length;
		if (bytes > 63) {
			throw new IllegalArgumentException("PostgreSQL identifier is " + bytes + " bytes; maximum is 63 bytes");
		}
		return "\"" + name.replace("\"", "\"\"") + "\"";
	}

	private static String physicalIdentifier(String name) {
		return quoteIdentifier(physicalName(name));
	}

	private static String columnReference(String alias, String quotedColumn) {
		return quoteIdentifier(alias) + "." + quotedColumn;
	}

	private String classIdentifier(String namespace, String className) {
		return physicalIdentifier(sandboxClassName(namespace, className));
	}

	@Override
	public String sandboxClassName(String sandboxId, String className) {
		if (sandboxTarget != null) return sandboxTarget.classTable(className);
		return inSandbox(sandboxId) ? sandboxId + className : className;
	}

	@Override
	public String sandboxObjectId(String sandboxId, String objectId) {
		return objectId;
	}

	@Override
	public JSONObject createRecordedClass(String namespace, Map<String, Object> definition) {
		String className = (String) definition.get("className");
		createClass(namespace, definition);
		try (var connection = openConnection(); var statement = connection.prepareStatement(
				"SELECT c.relname,n.nspname FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace WHERE c.oid=to_regclass(?)")) {
			statement.setString(1, classIdentifier(namespace, className));
			try (var rows = statement.executeQuery()) {
				if (!rows.next()) {
					throw sandboxClassFailure(className, "PostgreSQL did not identify the created table", null);
				}
				return JSONObject.of("kind", "table", "name", rows.getString(1), "schema", rows.getString(2));
			}
		} catch (SQLException failure) {
			throw sandboxClassFailure(className, databaseReason(failure), failure);
		}
	}

	@Override
	public void validateSandboxClasses(String namespace, List<Map<String, Object>> classes) {
		var names = new HashMap<String, String>();
		for (var cls : classes) {
			String className = (String) cls.get("className");
			try {
				String table = classIdentifier(namespace, className);
				String previous = names.putIfAbsent(table, className);
				if (previous != null) {
					throw new IllegalArgumentException("table name also resolves to class [" + previous + "]");
				}
				var columns = new HashMap<String, String>();
				for (var attribute : (List<Map<String, Object>>) cls.get("attrs")) {
					if (Boolean.FALSE.equals(attribute.get("enable"))) continue;
					String field = (String) attribute.get("name");
					validateSandboxColumn(columns, field);
				}
			} catch (IllegalArgumentException failure) {
				throw sandboxClassFailure(className, failure.getMessage(), failure);
			}
		}
	}

	private static void validateSandboxColumn(Map<String, String> columns, String field) {
		String column;
		try {
			column = physicalIdentifier(field);
		} catch (IllegalArgumentException failure) {
			throw new IllegalArgumentException("attribute [" + field + "]: " + failure.getMessage(), failure);
		}
		String previous = columns.putIfAbsent(column, field);
		if (previous != null) {
			throw new IllegalArgumentException("attributes [" + previous + "] and [" + field + "] resolve to the same column");
		}
	}

	@Override
	public boolean supportsSandbox() {
		return true;
	}

	@Override
	public void createNamespace(String namespace) {
	}

	@Override
	public void truncateNamespace(String namespace) {
		clearNamespace(namespace, "delete from ");
	}

	@Override
	public void dropNamespace(String namespace) {
		clearNamespace(namespace, "drop table ");
	}

	private void clearNamespace(String namespace, String command) {
		try {
			var tables = querySql("SELECT table_schema, table_name FROM information_schema.tables"
					+ " WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'");
			String prefix = namespace == null ? "" : physicalName(namespace);
			for (var entry : tables.toJavaList(JSONObject.class)) {
				String table = entry.getString("table_name");
				if (table.startsWith(prefix)) {
					executeSql(command + recordedTable(entry.getString("table_schema"), table));
				}
			}
		} catch (Exception failure) {
			throw new IllegalStateException("Sandbox structure operation failed: " + failure.getMessage(), failure);
		}
	}

	private static String recordedTable(String schema, String table) {
		return quoteIdentifier(schema) + "." + quoteIdentifier(table);
	}

	@Override
	public void dropRecordedResource(JSONObject resource) {
		if (!"table".equals(resource.getString("kind"))) {
			throw new IllegalArgumentException("Unknown sandbox resource: " + resource);
		}
		try {
			executeSql("drop table if exists " + (resource.getString("schema") == null ? quoteIdentifier(resource.getString("name"))
					: recordedTable(resource.getString("schema"), resource.getString("name"))));
		} catch (Exception failure) {
			throw new IllegalStateException("Cannot drop recorded sandbox table: " + resource, failure);
		}
	}

	static String columnType(String type) {
		return switch (type) {
			case "varchar" -> "varchar(200)";
			case "text" -> "text";
			case "int" -> "int4";
			case "long" -> "int8";
			case "float" -> "float4";
			case "double" -> "float8";
			case "boolean" -> "boolean";
			case "date" -> "date";
			case "timestamp", "datetime" -> "timestamp";
			case "vector" -> "text";
			default -> throw new IllegalArgumentException("Unsupported attribute type: " + type);
		};
	}

	@Override
	public void createClass(String namespace, Map<String, Object> classDef) {
		String className = (String) classDef.get("className");
		try {
			String fullClassName = classIdentifier(namespace, className);
			List<Map<String, Object>> attrs = (List<Map<String, Object>>) classDef.get("attrs");
			List<String> fields = new ArrayList<String>();
			if (attrs != null) {
				for (Map<String, Object> attr : attrs) {
					if (attr.get("enable") == null || (Boolean)attr.get("enable")) {
						String name = (String) attr.get("name");
						fields.add(physicalIdentifier(name) + " " + columnType((String) attr.get("type")));
					}
				}
			}

			StringBuilder sql = new StringBuilder();
			sql.append("create table ").append(fullClassName).append(" ( \n");
			for (int i = 0; i < fields.size(); i++) {
				String field = fields.get(i);
				sql.append(" ").append(field).append(" " + (i == fields.size() - 1 ? "" : ",") + "\n");
			}
			sql.append(" );");
			executeSql(sql.toString());
		} catch (SQLException failure) {
			throw sandboxClassFailure(className, databaseReason(failure), failure);
		} catch (IllegalArgumentException failure) {
			throw sandboxClassFailure(className, failure.getMessage(), failure);
		}
	}

	private static IllegalArgumentException sandboxClassFailure(String className, String reason, Throwable cause) {
		return new IllegalArgumentException("Cannot create sandbox for class [" + className + "]: " + reason, cause);
	}

	private static String databaseReason(SQLException failure) {
		for (Throwable cause : failure) {
			if (cause instanceof PSQLException pg && pg.getServerErrorMessage() != null) {
				return pg.getServerErrorMessage().getMessage();
			}
		}
		return "PostgreSQL operation failed (SQLSTATE " + failure.getSQLState() + ")";
	}

	/**
	 * Create the physical carrier of one relationship.
	 *
	 * <p>Only an {@code n:n} relationship needs one: its junction table is the thing the ontology
	 * relationship is stored in, and a data source that starts from nothing has no such table yet.
	 * An {@code fk} relationship is a column that already belongs to a class, and a {@code graph}
	 * relationship is an edge this source kind cannot store — neither has anything to create here,
	 * which is why this method stays silent for both instead of inventing a table.</p>
	 *
	 * <p>Idempotent on purpose: the environment build drops the namespace and creates every class and
	 * relationship again, so an interrupted run must be able to repeat itself.</p>
	 */
	@Override
	public void createEdgeType(String namespace, String edgeName) {
		Map<String, Object> relationshipRule = (Map<String, Object>) jsonRule.get("relationship_rule");
		OntologyRelation rel = OntologyRelation.of(edgeName, relationshipRule.get(edgeName),
				"relationship_rule[" + edgeName + "]");
		if (!rel.junction()) {
			return;
		}
		try {
			String table = junctionTable(namespace, rel);
			executeSql("create table if not exists " + table + " (\n"
					+ " " + physicalIdentifier(rel.linkTableFromField()) + " " + joinColumnType(rel.fromClass(), rel.fromField()) + ",\n"
					+ " " + physicalIdentifier(rel.linkTableToField()) + " " + joinColumnType(rel.toClass(), rel.toField()) + "\n"
					+ ");");
		} catch (SQLException failure) {
			throw sandboxClassFailure(rel.fromClass(), "relationship [" + edgeName + "]: " + databaseReason(failure), failure);
		} catch (IllegalArgumentException failure) {
			throw sandboxClassFailure(rel.fromClass(), "relationship [" + edgeName + "]: " + failure.getMessage(), failure);
		}
	}

	/** The SQL type of a class's join column, so a junction column holds the same values its end does. */
	private String joinColumnType(String className, String fieldName) {
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		for (Map<String, Object> classDef : classDefs) {
			if (!className.equals(classDef.get("className"))) {
				continue;
			}
			List<Map<String, Object>> attrs = (List<Map<String, Object>>)classDef.get("attrs");
			if (attrs == null) {
				break;
			}
			for (Map<String, Object> attr : attrs) {
				if (!fieldName.equals(attr.get("name"))) {
					continue;
				}
				return columnType((String) attr.get("type"));
			}
		}
		return "varchar(200)";
	}

	@Override
	public void insertObjects(String namespace, Map<String, Object> classDef, JSONArray objs) throws Exception {
		SimpleDateFormat ymd = new SimpleDateFormat("yyyy-MM-dd");
		SimpleDateFormat ymdhms = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss");

		String fullClassName = classIdentifier(namespace, (String) classDef.get("className"));

		// Field list
		int idIndex = -1;
		List<String> fields = new ArrayList<String>();
		Map<String, String> attrTypeMap = new HashMap<String, String>();
		if (classDef.get("attrs") != null) {
			List<Map<String, Object>> attrDefs = (List<Map<String, Object>>)classDef.get("attrs");
			for (Map<String, Object> attrDef : attrDefs) {
				if (attrDef.get("enable") == null || (Boolean)attrDef.get("enable")) {
					if (attrDef.get("primaryKey") != null && (Boolean)attrDef.get("primaryKey")) {
						idIndex = fields.size();
					}
					fields.add((String)attrDef.get("name"));
					attrTypeMap.put((String)attrDef.get("name"), (String)attrDef.get("type"));
				}
			}
		}

		if (idIndex >= 0) {
			String pk = fields.get(idIndex);

			List<String> sqls = new ArrayList<String>();
			for (int i = 0; i < objs.size(); i++) {
				JSONObject obj = objs.getJSONObject(i);
				if (obj.get(pk) == null || "".equals(obj.getString(pk).trim())) {
					throw new Exception("The insert statement must contain the primary key [" + pk + "] field");
				}

				// Build mql: insert into /aaa/bbb(f1,f2,...) values(?,?,...)
				StringBuilder sql = new StringBuilder();
				sql.append("insert into ").append(fullClassName).append("(");
				sql.append(fields.stream().map(PostgreAdapter::physicalIdentifier).collect(Collectors.joining(",")));
				sql.append(") values(");
				for (int j = 0; j < fields.size(); j++) {
					if (j > 0) {
						sql.append(",");
					}
					String type = attrTypeMap.get(fields.get(j));
					Object value = obj.get(fields.get(j));
					if (value != null) {
						sql.append(toSqlValue(type, value, ymd, ymdhms));
					} else {
						sql.append("null");
					}
				}
				sql.append(")");

				sqls.add(sql.toString());
			}
			executeSql(sqls);
		} else {
			throw new Exception("The insert statement must contain the primary key field");
		}
	}

	private boolean inSandbox(String sandboxId) {
		return sandboxId != null && !"".equals(sandboxId.trim());
	}

	@Override
	public void updateObjects(String namespace, Map<String, Object> classDef, JSONObject setValues, JSONObject where)
			throws Exception {
		SimpleDateFormat ymd = new SimpleDateFormat("yyyy-MM-dd");
		SimpleDateFormat ymdhms = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss");

		String fullClassName = classIdentifier(namespace, (String) classDef.get("className"));

		// Field list
		Map<String, String> attrTypeMap = new HashMap<String, String>();
		String pk = null;
		if (classDef.get("attrs") != null) {
			List<Map<String, Object>> attrDefs = (List<Map<String, Object>>)classDef.get("attrs");
			for (Map<String, Object> attrDef : attrDefs) {
				if (attrDef.get("enable") == null || (Boolean)attrDef.get("enable")) {
					if (attrDef.get("primaryKey") != null && (Boolean)attrDef.get("primaryKey")) {
						pk = (String)attrDef.get("name");
					}
					attrTypeMap.put((String)attrDef.get("name"), (String)attrDef.get("type"));
				}
			}
		}

		String setStr = "";
		for (String key : setValues.keySet()) {
			if (key.equals(pk)) {
				throw new Exception("Updating the primary key [" + pk + "] field is not allowed");
			}
			String type = attrTypeMap.get(key);
			if (type != null) {
				Object value = setValues.get(key);
				setStr += physicalIdentifier(key) + " = ";
				if (value != null) {
					setStr += toSqlValue(type, value, ymd, ymdhms);
				} else {
					setStr += "null";
				}
				setStr += ",";
			} else {
				throw new Exception("Field [" + key + "] does not exist");
			}
		}
		if (setStr.length() > 0) {
			setStr = setStr.substring(0, setStr.length() - 1);
		}
		String sql = "update " + fullClassName + " set " + setStr;
		String whereStr = generateWhere(where, attrTypeMap, ymd, ymdhms);
		if (!"".equals(whereStr.trim())) {
			sql += " where " + whereStr;
		}

		executeSql(sql);
	}

	private String generateWhere(JSONObject condition, Map<String, String> attrTypeMap, SimpleDateFormat ymd, SimpleDateFormat ymdhms) throws Exception {
		String whereStr = "";
	    if (condition != null) {
	        whereStr = buildWhere(condition, true, attrTypeMap, ymd, ymdhms);
	    }
	    return whereStr;
	}

	/**
	 * Recursively build the where fragment
	 * @param condition   condition JSON (single-attribute condition or logic condition)
	 * @param topLevel    whether this is the top level (no parentheses at the top level, parentheses for nested logic)
	 */
	private String buildWhere(JSONObject condition, boolean topLevel, Map<String, String> attrTypeMap, SimpleDateFormat ymd, SimpleDateFormat ymdhms) throws Exception {
        if (topLevel) io.ontomato.dataengine.util.WriteWhereValidator.validate(condition, attrTypeMap::containsKey);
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
	            parts.add(buildWhere(list.getJSONObject(i), false, attrTypeMap, ymd, ymdhms));
	        }
	        String joined = String.join(connector, parts);
	        return topLevel ? joined : "(" + joined + ")";
	    }

	    // Single-attribute condition
	    String field = condition.getString("field");
	    String type = attrTypeMap.get(field);
	    String column = physicalIdentifier(field);
	    switch (operator) {
	        case "=":
	        case "!=":
	        case ">":
	        case ">=":
	        case "<":
	        case "<=":
	        case "like":
	        	Object value = condition.get("value");
	        	String valueSql = toSqlValue(type, value, ymd, ymdhms);
	            return column + " " + operator + " " + valueSql;
	        case "between":
	            JSONArray betweenArr = condition.getJSONArray("value");
	            return column + " between " + toSqlValue(type, betweenArr.get(0), ymd, ymdhms) + " and " + toSqlValue(type, betweenArr.get(1), ymd, ymdhms);
	        case "in":
	        	JSONArray vs = condition.getJSONArray("value");
	        	String inValue = "(";
	        	for (int i = 0; i < vs.size(); i++) {
	        		inValue += toSqlValue(type, vs.get(i), ymd, ymdhms) + (i == vs.size() - 1 ? ")" : ",");
	        	}
	            return column + " in " + inValue;
	        case "is":
	            return column + " is null";
	        case "is not":
	            return column + " is not null";
	        default:
	            throw new IllegalArgumentException("Invalid where condition: " + condition);
	    }
	}

	/** A time condition value is passed through verbatim: the source's own time convention is never re-interpreted. */
	private static String timeLiteral(Object value) {
		return "'" + String.valueOf(value).replace("'", "''") + "'";
	}

	private static final DateTimeFormatter TEMPORAL_TEXT = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss");

	/** A temporal column is a date/time type, returned as its own text rather than re-rendered in the process zone. */
	private static boolean isTemporalColumn(int sqlType) {
		return sqlType == Types.DATE || sqlType == Types.TIME || sqlType == Types.TIMESTAMP
				|| sqlType == Types.TIME_WITH_TIMEZONE || sqlType == Types.TIMESTAMP_WITH_TIMEZONE;
	}

	/**
	 * The source's own text for a temporal column: a naive value keeps its wall clock, a tz-aware value
	 * keeps its offset, and the process zone is never applied. A driver without the typed read falls
	 * back to its own string form.
	 */
	private static Object temporalValue(ResultSet rs, int i, int sqlType) throws SQLException {
		try {
			switch (sqlType) {
				case Types.DATE: {
					LocalDate d = rs.getObject(i, LocalDate.class);
					return d == null ? null : d.toString();
				}
				case Types.TIME: {
					LocalTime t = rs.getObject(i, LocalTime.class);
					return t == null ? null : t.toString();
				}
				case Types.TIMESTAMP: {
					LocalDateTime dt = rs.getObject(i, LocalDateTime.class);
					return dt == null ? null : dt.format(TEMPORAL_TEXT);
				}
				default: {
					OffsetDateTime odt = rs.getObject(i, OffsetDateTime.class);
					return odt == null ? null : odt.toString();
				}
			}
		} catch (SQLException e) {
			return rs.getString(i);
		}
	}

	private static String booleanLiteral(Object value) {
		return ((Boolean) value).toString();
	}

	private String toSqlValue(String type, Object value, SimpleDateFormat ymd, SimpleDateFormat ymdhms) throws Exception {
		String valueSql = "";
		if ("varchar".equals(type) || "text".equals(type) || "vector".equals(type)) {
			String strValue = "vector".equals(type) && value != null && !(value instanceof String)
					? JSON.toJSONString(value) : (String)value;
            valueSql = "'" + strValue.replace("'", "''") + "'";
		} else if ("int".equals(type) || "long".equals(type) || "float".equals(type) || "double".equals(type)) {
			valueSql = value + "";
		} else if ("boolean".equals(type)) {
			valueSql = booleanLiteral(value);
		} else if ("date".equals(type)) {
			try {
				valueSql = "'" + ymd.format(ymd.parse((String)value)) + "'";
			} catch (Exception e) {
				log.error(e.getMessage(), e);
				throw new Exception("Invalid format for a date field, expected yyyy-MM-dd");
			}
		} else if ("timestamp".equals(type) || "datetime".equals(type)) {
			try {
				valueSql = "'" + ymdhms.format(ymdhms.parse((String)value)) + "'";
			} catch (Exception e) {
				log.error(e.getMessage(), e);
				throw new Exception("Invalid format for a timestamp field, expected yyyy-MM-dd HH:mm:ss");
			}
		}
		return valueSql;
	}

	@Override
	public void deleteObjects(String namespace, Map<String, Object> classDef, JSONObject where) throws Exception {
		SimpleDateFormat ymd = new SimpleDateFormat("yyyy-MM-dd");
		SimpleDateFormat ymdhms = new SimpleDateFormat("yyyy-MM-dd HH:mm:ss");

		String fullClassName = classIdentifier(namespace, (String) classDef.get("className"));

		Map<String, String> attrTypeMap = new HashMap<String, String>();
		if (classDef.get("attrs") != null) {
			List<Map<String, Object>> attrDefs = (List<Map<String, Object>>)classDef.get("attrs");
			for (Map<String, Object> attrDef : attrDefs) {
				if (attrDef.get("enable") == null || (Boolean)attrDef.get("enable")) {
					attrTypeMap.put((String)attrDef.get("name"), (String)attrDef.get("type"));
				}
			}
		}

		String sql = "delete from " + fullClassName;
		String whereStr = generateWhere(where, attrTypeMap, ymd, ymdhms);
		if (!"".equals(whereStr.trim())) {
			sql += " where " + whereStr;
		}

		executeSql(sql);
	}

	@Override
	public void createEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		Map<String, Object> relationship_rule = (Map<String, Object>)jsonRule.get("relationship_rule");
		Map<String, Object> sourceClassDef = null;
		Map<String, Object> targetClassDef = null;
		for (Map<String, Object> classDef : classDefs) {
			if (classDef.get("className").equals(sourceClassName)) {
				sourceClassDef = classDef;
			}
			if (classDef.get("className").equals(targetClassName)) {
				targetClassDef = classDef;
			}
		}
		OntologyRelation rel = OntologyRelation.of(relationName, relationship_rule.get(relationName),
				"relationship_rule[" + relationName + "]");

		if (sourceClassDef == null || targetClassDef == null || !rel.fromEnd(sourceClassName)
				|| !rel.toClass().equals(targetClassName)) {
			throw new Exception("Object class [" + sourceClassName + "] and object class [" + targetClassName + "] have no relationship definition [" + relationName + "]");
		}
		if (rel.junction()) {
			// One semantic edge is one junction row; the two classes themselves are never touched.
			insertJunctionRow(namespace, rel, sourceObjId, targetObjId);
			return;
		}
		if (!rel.usesKeyFields()) {
			throw new UnsupportedDataAdapterOperationException("postgresql",
					"an edge stored as a graph relationship; relationship [" + relationName + "] declares type '"
							+ rel.kind() + "' but this source stores edges as key columns");
		}

		String sourcePk = DslUtil.getPrimaryKey(sourceClassDef);
		String targetPk = DslUtil.getPrimaryKey(targetClassDef);
		String sourceInnerField = rel.fromField();
		String targetInnerField = rel.toField();

		String sql = null;
		if (sourcePk.equals(sourceInnerField)) {
			if (targetPk.equals(targetInnerField)) {
				// Both join fields are the classes' own primary keys: a 1:1 link where the two rows share
				// one key value. Nothing to write — the connection IS the equal key. Deliberately not a gap.
				return;
			} else {
				String fullClassName = classIdentifier(namespace, targetClassName);
				sql = "update " + fullClassName + " set " + physicalIdentifier(targetInnerField) + " = " + toSqlValue("varchar", sourceObjId, null, null) + " where " + physicalIdentifier(targetPk) + " = " + toSqlValue("varchar", targetObjId, null, null);
			}
		} else {
			if (targetPk.equals(targetInnerField)) {
				String fullClassName = classIdentifier(namespace, sourceClassName);
				sql = "update " + fullClassName + " set " + physicalIdentifier(sourceInnerField) + " = " + toSqlValue("varchar", targetObjId, null, null) + " where " + physicalIdentifier(sourcePk) + " = " + toSqlValue("varchar", sourceObjId, null, null);
			} else {
				// Neither end is a primary key: there is no column that can carry this connection, so a
				// junction table is the only realization. Declaring type 'fk' therefore made the
				// relationship unexecutable, and saying so beats silently writing nothing.
				throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
						"relationship_rule[" + relationName + "]",
						"relationship [" + relationName + "] joins two non-key fields (" + sourceInnerField + ", "
								+ targetInnerField + "), which needs a junction table; declare it as n:n with a linkTable");
			}
		}

		if (sql != null) {
			executeSql(sql);
		}
	}

	/** Insert one junction row, or leave it alone when this exact pairing is already recorded. */
	private void insertJunctionRow(String namespace, OntologyRelation rel, String sourceObjId, String targetObjId)
			throws Exception {
		String table = junctionTable(namespace, rel);
		String sql = "insert into " + table + " (" + physicalIdentifier(rel.linkTableFromField()) + ", " + physicalIdentifier(rel.linkTableToField()) + ")"
				+ " select " + toSqlValue("varchar", sourceObjId, null, null) + ", "
				+ toSqlValue("varchar", targetObjId, null, null)
				+ " where not exists (select 1 from " + table + " where " + physicalIdentifier(rel.linkTableFromField()) + " = "
				+ toSqlValue("varchar", sourceObjId, null, null) + " and " + physicalIdentifier(rel.linkTableToField()) + " = "
				+ toSqlValue("varchar", targetObjId, null, null) + ")";
		executeSql(sql);
	}

	/**
	 * The junction table name as the read path must spell it.
	 *
	 * <p>A sandbox run prefixes every class table with the namespace before the DSL reaches this
	 * adapter, and the junction table has to follow the same rule or the query would read the
	 * production junction. The prefix is recovered from a class definition rather than passed in,
	 * because the read path receives the already-rewritten names and nothing else.</p>
	 */
	private String junctionTableName(OntologyRelation rel) {
		if (sandboxTarget != null) return physicalIdentifier(sandboxTarget.edgeTable(rel.name()));
		String prefix = "";
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		if (classDefs != null) {
			for (Map<String, Object> classDef : classDefs) {
				String className = (String)classDef.get("className");
				if (className != null && rel.fromClass() != null && className.endsWith(rel.fromClass())
						&& !className.equals(rel.fromClass())) {
					prefix = className.substring(0, className.length() - rel.fromClass().length());
					break;
				}
			}
		}
		return classIdentifier(prefix, rel.linkTable());
	}

	/**
	 * Whether a class name as the DSL carries it names the given ontomap class. A sandbox run rewrites
	 * every class name with the namespace prefix before the DSL reaches this adapter, so the comparison
	 * cannot be plain equality.
	 */
	private boolean classMatches(String dslClassName, String ontoClassName) {
		if (sandboxTarget != null) return dslClassName.equals(sandboxTarget.classTable(ontoClassName));
		if (ontoClassName == null) {
			return false;
		}
		if (ontoClassName.equals(dslClassName)) {
			return true;
		}
		return dslClassName != null && dslClassName.endsWith(ontoClassName);
	}

	/** The junction table's physical name: it follows the same namespace rule as a class's table. */
	private String junctionTable(String namespace, OntologyRelation rel) {
		if (sandboxTarget != null) return physicalIdentifier(sandboxTarget.edgeTable(rel.name()));
		return classIdentifier(namespace, rel.linkTable());
	}

	@Override
	public void deleteEdge(String namespace, String relationName, String sourceClassName, String sourceObjId,
			String targetClassName, String targetObjId) throws Exception {
		List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
		Map<String, Object> relationship_rule = (Map<String, Object>)jsonRule.get("relationship_rule");
		Map<String, Object> sourceClassDef = null;
		Map<String, Object> targetClassDef = null;
		for (Map<String, Object> classDef : classDefs) {
			if (classDef.get("className").equals(sourceClassName)) {
				sourceClassDef = classDef;
			}
			if (classDef.get("className").equals(targetClassName)) {
				targetClassDef = classDef;
			}
		}
		OntologyRelation rel = OntologyRelation.of(relationName, relationship_rule.get(relationName),
				"relationship_rule[" + relationName + "]");

		if (sourceClassDef == null || targetClassDef == null || !rel.fromEnd(sourceClassName)
				|| !rel.toClass().equals(targetClassName)) {
			throw new Exception("Object class [" + sourceClassName + "] and object class [" + targetClassName + "] have no relationship definition [" + relationName + "]");
		}
		if (rel.junction()) {
			String table = junctionTable(namespace, rel);
			executeSql("delete from " + table + " where " + physicalIdentifier(rel.linkTableFromField()) + " = "
					+ toSqlValue("varchar", sourceObjId, null, null) + " and " + physicalIdentifier(rel.linkTableToField()) + " = "
					+ toSqlValue("varchar", targetObjId, null, null));
			return;
		}
		if (!rel.usesKeyFields()) {
			throw new UnsupportedDataAdapterOperationException("postgresql",
					"an edge stored as a graph relationship; relationship [" + relationName + "] declares type '"
							+ rel.kind() + "' but this source stores edges as key columns");
		}

		String sourcePk = DslUtil.getPrimaryKey(sourceClassDef);
		String targetPk = DslUtil.getPrimaryKey(targetClassDef);
		String sourceInnerField = rel.fromField();
		String targetInnerField = rel.toField();

		String sql = null;
		if (sourcePk.equals(sourceInnerField)) {
			if (targetPk.equals(targetInnerField)) {
				// A 1:1 shared key: the connection is the equal key value, so there is no column to clear.
				return;
			} else {
				String fullClassName = classIdentifier(namespace, targetClassName);
				sql = "update " + fullClassName + " set " + physicalIdentifier(targetInnerField) + " = null where " + physicalIdentifier(targetPk) + " = " + toSqlValue("varchar", targetObjId, null, null);
			}
		} else {
			if (targetPk.equals(targetInnerField)) {
				String fullClassName = classIdentifier(namespace, sourceClassName);
				sql = "update " + fullClassName + " set " + physicalIdentifier(sourceInnerField) + " = null where " + physicalIdentifier(sourcePk) + " = " + toSqlValue("varchar", sourceObjId, null, null);
			} else {
				throw new DslContractViolationException(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
						"relationship_rule[" + relationName + "]",
						"relationship [" + relationName + "] joins two non-key fields (" + sourceInnerField + ", "
								+ targetInnerField + "), which needs a junction table; declare it as n:n with a linkTable");
			}
		}

		if (sql != null) {
			executeSql(sql);
		}
	}

	private void executeSql(String sql) throws SQLException {
		List<String> sqls = new ArrayList<String>();
		sqls.add(sql);
		executeSql(sqls);
	}

	private void executeSql(List<String> sqls) throws SQLException {
		Connection conn = null;
		Statement st = null;

		try {
			conn = openConnection();
			conn.setAutoCommit(false);
			st = conn.createStatement();
			for (String sql : sqls) {
				st.addBatch(sql);
			}
			st.executeBatch();
			conn.commit();
		} catch (SQLException e) {
			if (conn != null) {
				try {
					conn.rollback();
				} catch (Exception e1) {
					log.error(e1.getMessage(), e1);
				}
			}
			throw e;
		} finally {
			if (st != null) {
				try { st.close(); } catch (Exception e) { log.error(e.getMessage(), e); }
			}
			if (conn != null) {
				try { conn.close(); } catch (Exception e) { log.error(e.getMessage(), e); }
			}
		}
	}

	@Override
	public JSONArray queryVectorAttr(Map<String, Object> classDef, String attrName, String objectId) throws Exception {
		String fullClassName = (String) classDef.get("className");
		String pk = DslUtil.getPrimaryKey(classDef);
		String sql = "select " + physicalIdentifier(attrName) + " from " + physicalIdentifier(fullClassName)
				+ " where " + physicalIdentifier(pk) + " = '" + objectId.replace("'", "''") + "'";
		JSONArray rows = querySql(sql);
		if (rows == null || rows.isEmpty()) {
			throw new IllegalArgumentException("Object " + objectId + " of class " + fullClassName + " does not exist");
		}
		Object value = rows.getJSONObject(0).get(physicalName(attrName));
		return DslUtil.parseVectorAttr(value);
	}

	@Override
	public Map<String, Object> query(JSONObject dsl, String sandboxId, String domainId, VectorResourceDao vectorResourceDao, DataRagConfig dataRagConfig, UserDataPermission permission) throws Exception {
		boolean inSandbox = inSandbox(sandboxId);
		if (inSandbox && referencesInterface(dsl, jsonRule)) {
			throw new DslContractViolationException(
					DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT,
					"class",
					"Interface reads are not supported in a sandbox");
		}

		JSONArray dsls = new JSONArray();
    	dsls.add(dsl);
		List<Map<String, Object>> classDefs = OntologyInterfaceRegistry.readTypes(jsonRule);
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
				String className = sandboxClassName(sandboxId, (String) classDef.get("className"));
				classDef.put("className", className);
			}
			String sandboxDslStr = rewriteSandboxDsl(dslStr, sandboxId);
			result = HttpRequestUtil.executeDsl(dataRagConfig, this, sandboxDslStr, null, true, jsonRule, vectorResourceDao, sandboxPermission, DslExecutionMode.OPTIMIZED, domainId)[1];
			data = result.data();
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

	private static boolean referencesInterface(Object value, Map<String, Object> jsonRule) {
		if (value instanceof Map<?, ?> map) {
			Object className = map.get("class");
			if (className instanceof String name && OntologyInterfaceRegistry.isInterface(jsonRule, name)) {
				return true;
			}
			for (Object child : map.values()) {
				if (referencesInterface(child, jsonRule)) return true;
			}
		} else if (value instanceof Iterable<?> items) {
			for (Object child : items) {
				if (referencesInterface(child, jsonRule)) return true;
			}
		}
		return false;
	}



}
