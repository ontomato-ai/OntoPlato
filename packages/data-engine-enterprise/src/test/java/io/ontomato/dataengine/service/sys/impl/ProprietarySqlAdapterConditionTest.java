package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.sql.Connection;
import java.sql.DriverManager;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.function.BiFunction;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.Arguments;
import org.junit.jupiter.params.provider.MethodSource;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.Db2Adapter;
import io.ontomato.dataengine.dataAdapter.DmAdapter;
import io.ontomato.dataengine.dataAdapter.DslContractViolationException;
import io.ontomato.dataengine.dataAdapter.OracleAdapter;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DslPermissionUtil;

/**
 * The Oracle, DB2 and DM adapters' own read queries, executed on H2 in the matching compatibility mode (no
 * proprietary instance is available here): not, escaped like patterns and bound row conditions keep exactly the
 * rows their condition allows, and a condition the adapter cannot render fails instead of being dropped.
 */
class ProprietarySqlAdapterConditionTest {

    static List<Arguments> adapters() {
        return List.of(
                Arguments.of("Oracle", "Oracle", (BiFunction<DataAdapterConnection, Map<String, Object>, DataAdapter>) OracleAdapter::new),
                Arguments.of("DB2", "DB2", (BiFunction<DataAdapterConnection, Map<String, Object>, DataAdapter>) Db2Adapter::new),
                Arguments.of("DM", "Oracle", (BiFunction<DataAdapterConnection, Map<String, Object>, DataAdapter>) DmAdapter::new));
    }

    static DataAdapter leads(String name, String mode,
            BiFunction<DataAdapterConnection, Map<String, Object>, DataAdapter> factory) throws Exception {
        DataAdapterConnection connection = new DataAdapterConnection();
        connection.put("url", "jdbc:h2:mem:" + name + System.nanoTime() + ";MODE=" + mode + ";DB_CLOSE_DELAY=-1");
        try (Connection c = DriverManager.getConnection(connection.get("url"))) {
            c.createStatement().execute("CREATE TABLE lead (\"id\" VARCHAR(20), \"region\" VARCHAR(20), "
                    + "\"owner\" VARCHAR(20), \"supporters\" VARCHAR(40), \"amount\" INT)");
            c.createStatement().execute("INSERT INTO lead VALUES ('L1', '华东', '甲', '50%_off', 10), "
                    + "('L2', '华北', '乙', 'acb', 20), ('L3', '华南', '丙', 'a_b', 30), ('L4', NULL, NULL, 'x', 40)");
        }
        return factory.apply(connection, Map.of("classDef", List.of(ParameterizedRowConditionExecutionTest.LEAD_CLASS),
                "relationship_rule", Map.of()));
    }

    static JSONObject leadQuery(JSONObject properties) {
        JSONObject object = JSONObject.of("class", "lead", "variable", "l", "idx", 0);
        if (properties != null) object.put("conditions", JSONObject.of("properties", properties));
        JSONObject step = new JSONObject();
        step.put("graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))));
        step.put("output", JSONObject.of("fields", JSONArray.of(JSONObject.of("variable", "l", "field", "id", "as", "id"))));
        return JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)));
    }

    static Set<String> ids(DataAdapter adapter, JSONObject dsl) throws Exception {
        String result = adapter.executeDsl(JSONArray.of(dsl).toJSONString(), "h2", null, new ArrayList<>());
        Set<String> ids = new TreeSet<>();
        for (Object row : JSON.parseArray(result).getJSONObject(0).getJSONArray("answer")) {
            ids.add(((JSONObject) row).getString("id"));
        }
        return ids;
    }

    static JSONObject cond(String json) {
        return JSON.parseObject(json.replace('\'', '"'));
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("adapters")
    void readQueriesKeepEveryCondition(String name, String mode,
            BiFunction<DataAdapterConnection, Map<String, Object>, DataAdapter> factory) throws Exception {
        DataAdapter adapter = leads(name, mode, factory);

        assertEquals(Set.of("L2", "L3"), ids(adapter, leadQuery(cond(
                "{'operator':'logic','not':[{'field':'region','operator':'=','value':'华东'}]}"))));
        assertEquals(Set.of("L3"), ids(adapter, leadQuery(cond("{'operator':'logic','and':[{'operator':'logic','not':["
                + "{'operator':'logic','or':[{'field':'region','operator':'=','value':'华东'},"
                + "{'field':'region','operator':'=','value':'华北'}]}]},{'field':'amount','operator':'>','value':5}]}"))));
        // Unescaped like keeps its wildcards; an escape character makes % and _ literal.
        assertEquals(Set.of("L2", "L3"), ids(adapter, leadQuery(cond(
                "{'operator':'logic','and':[{'field':'supporters','operator':'like','value':'a_b'}]}"))));
        assertEquals(Set.of("L3"), ids(adapter, leadQuery(cond(
                "{'operator':'logic','and':[{'field':'supporters','operator':'like','value':'a\\\\_b','escape':'\\\\'}]}"))));
        assertEquals(Set.of("L1"), ids(adapter, leadQuery(cond(
                "{'operator':'logic','and':[{'field':'supporters','operator':'like','value':'\\\\%','escape':'\\\\'}]}"))));

        for (String unrenderable : List.of(
                "{'operator':'logic','not':[{'field':'region','operator':'=','value':'华东'},"
                        + "{'field':'region','operator':'=','value':'华北'}]}",
                "{'operator':'logic','and':[{'field':'amount','operator':'like','value':'1'}]}",
                "{'operator':'logic','or':[{'field':'region','operator':'=','value':'华东'},"
                        + "{'field':'region','operator':'regexp','value':'.*'}]}")) {
            assertThrows(DslContractViolationException.class, () -> ids(adapter, leadQuery(cond(unrenderable))),
                    unrenderable);
        }
    }

    @Test
    void oracleSplitsAnInListLongerThanOracleAcceptsWithoutChangingTheRows() throws Exception {
        DataAdapter adapter = leads("Oracle", "Oracle", OracleAdapter::new);
        JSONArray owners = new JSONArray();
        for (int i = 0; i < 2500; i++) owners.add("o" + i);
        owners.set(1500, "甲");
        owners.set(2400, "丙");
        JSONObject in = JSONObject.of("field", "owner", "operator", "in", "value", owners);

        List<String> sql = new ArrayList<>();
        String result = adapter.executeDsl(JSONArray.of(leadQuery(JSONObject.of("operator", "logic", "and",
                JSONArray.of(in)))).toJSONString(), "h2", null, sql);
        Set<String> ids = new TreeSet<>();
        for (Object row : JSON.parseArray(result).getJSONObject(0).getJSONArray("answer")) {
            ids.add(((JSONObject) row).getString("id"));
        }
        assertEquals(Set.of("L1", "L3"), ids);
        // Oracle takes at most 1000 expressions per list (ORA-01795): three lists, every value once.
        Matcher lists = Pattern.compile("\"l\"\\.\"owner\" in \\(([^)]*)\\)").matcher(sql.getFirst());
        List<Integer> sizes = new ArrayList<>();
        while (lists.find()) sizes.add(lists.group(1).split(",").length);
        assertEquals(List.of(1000, 1000, 500), sizes);
        assertTrue(sql.getFirst().contains(") or \"l\".\"owner\" in ("), sql.getFirst());

        // Negated, the split list still excludes exactly its values; L4's NULL owner stays unknown.
        assertEquals(Set.of("L2"), ProprietarySqlAdapterConditionTest.ids(adapter, leadQuery(JSONObject.of(
                "operator", "logic", "not", JSONArray.of(in)))));
    }

    @ParameterizedTest(name = "{0}")
    @MethodSource("adapters")
    void aBoundParameterValueIsMatchedAsText(String name, String mode,
            BiFunction<DataAdapterConnection, Map<String, Object>, DataAdapter> factory) throws Exception {
        DataAdapter adapter = leads(name, mode, factory);
        UserDataPermission permission = ParameterizedRowConditionExecutionTest.granted(cond(
                "{'operator':'logic','and':[{'field':'supporters','operator':'like','value':'%{{account.userName}}%'}]}")
                .toJSONString(), w -> ParameterizedRowConditionExecutionTest.user(w, "emp3").setUserName("a_b"));

        Object[] injected = DslPermissionUtil.addRowPermission(JSONArray.of(leadQuery(null)).toJSONString(),
                List.of(ParameterizedRowConditionExecutionTest.LEAD_CLASS), permission);

        assertEquals(Set.of("L3"), ids(adapter, (JSONObject) injected[0]));
    }
}
