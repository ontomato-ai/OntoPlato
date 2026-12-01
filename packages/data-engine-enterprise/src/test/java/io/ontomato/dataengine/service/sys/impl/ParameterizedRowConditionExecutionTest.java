package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.DriverManager;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.function.Consumer;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysUser;
import io.ontomato.dataengine.dataAdapter.DataAdapterConnection;
import io.ontomato.dataengine.dataAdapter.DuckDBAdapter;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import io.ontomato.dataengine.util.DslPermissionUtil;

/**
 * Row conditions with user parameters, from the stored policy through the effective-permission chain, injected by
 * the production DSL permission step and executed by a real engine (an embedded DuckDB file database): the rows,
 * counts, groups and pages a user gets.
 */
public class ParameterizedRowConditionExecutionTest {

    public static final Map<String, Object> LEAD_CLASS = Map.of("className", "lead", "attrs", List.of(
            attr("id", "varchar", true), attr("region", "varchar", false), attr("owner", "varchar", false),
            attr("supporters", "varchar", false), attr("amount", "int", false)));

    static Map<String, Object> attr(String name, String type, boolean primaryKey) {
        return Map.of("name", name, "type", type, "primaryKey", primaryKey, "enable", true);
    }

    private static DuckDBAdapter adapter;

    /** The lead table in a DuckDB file database, created once per test JVM for every class that queries it. */
    static synchronized DuckDBAdapter adapter() throws Exception {
        if (adapter == null) adapter = leads(Files.createTempDirectory("leads"));
        return adapter;
    }

    private static DuckDBAdapter leads(Path dir) throws Exception {
        dir.toFile().deleteOnExit();
        dir.resolve("leads.duckdb").toFile().deleteOnExit();
        DataAdapterConnection connection = new DataAdapterConnection();
        connection.put("url", "jdbc:duckdb:" + dir.resolve("leads.duckdb"));
        try (var ignored = DriverManager.getConnection(connection.get("url"))) {
            // opening the file database creates it
        }
        JSONObject classDef = JSON.parseObject(JSON.toJSONString(LEAD_CLASS));
        DuckDBAdapter adapter = new DuckDBAdapter(connection, Map.of("classDef", List.of(classDef), "relationship_rule", Map.of()));
        adapter.createClass("", classDef);
        JSONArray rows = new JSONArray();
        Object[][] leads = {
                { "L1", "华东", "甲", "甲、丙", 10 },
                { "L2", "华东", "乙", "", 20 },
                { "L3", "华北", "乙", "乙", 30 },
                { "L4", "华北", "甲", null, 40 },
                { "L5", "华南", "丙", "甲", 50 },
                { "L6", "华南", "丁", "{{account.loginCode}}", 60 },
                { "L7", "西北", "{{account.userName}}", null, 70 },
                // Supporter lists separated by 、 without spaces; no region or owner, so only supporter rules reach them.
                { "L8", null, null, "acb", 80 },
                { "L9", null, null, "a_b、x%y\\z", 90 },
                { "L10", null, null, "张三丰、李四", 100 },
                { "L11", null, null, "李四、张三", 110 },
                { "L12", null, null, "王五、张三、赵六", 120 },
                { "L13", null, null, "张三", 130 },
                { "L14", null, null, "张三、王五", 140 } };
        for (Object[] lead : leads) {
            JSONObject row = new JSONObject();
            row.put("id", lead[0]); row.put("region", lead[1]); row.put("owner", lead[2]);
            row.put("supporters", lead[3]); row.put("amount", lead[4]);
            rows.add(row);
        }
        adapter.insertObjects("", classDef, rows);
        return adapter;
    }

    static String condition(String json) {
        return json.replace('\'', '"');
    }

    public static SysUser user(OrganizationWorld w, String id) {
        return w.users.records().stream().filter(u -> u.getId().equals(id)).findFirst().orElseThrow();
    }

    /** emp3 (userName 甲, region 华东 unless changed) holding only the given lead condition. */
    public static UserDataPermission granted(String rowCondition, Consumer<OrganizationWorld> facts) throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        user(w, "emp3").setUserName("甲");
        w.customAttr("emp3", "A", "region", "华东");
        facts.accept(w);
        w.role("leadRole", "A");
        w.dataPolicy("leadPolicy", "A", "leadRole", "lead", rowCondition, "{\"amount\":1}");
        w.directRoles.records().add(SysRoleUserRlt.builder().id("lead-emp3").userId("emp3").roleId("leadRole").build());
        return w.view("emp3").effectiveDataPermission();
    }

    public static Set<String> ids(UserDataPermission permission) throws Exception {
        Set<String> ids = new TreeSet<>();
        for (Object row : run(permission, JSONArray.of(field("id", "id")), null, null, null)) {
            ids.add(((JSONObject) row).getString("id"));
        }
        return ids;
    }

    static JSONObject field(String name, String as) {
        JSONObject field = new JSONObject();
        field.put("variable", "l"); field.put("field", name); field.put("as", as);
        return field;
    }

    /** One DSL query over leads, with the user's row permission injected as production does before execution. */
    static JSONArray run(UserDataPermission permission, JSONArray fields, JSONObject groupBy, JSONObject sort,
            JSONObject limit) throws Exception {
        JSONObject output = new JSONObject();
        output.put("fields", fields);
        if (groupBy != null) output.put("group_by", groupBy);
        if (sort != null) output.put("sort", sort);
        if (limit != null) output.put("limit", limit);
        JSONObject object = new JSONObject();
        object.put("class", "lead"); object.put("variable", "l"); object.put("idx", 0);
        JSONObject step = new JSONObject();
        step.put("graph", JSONObject.of("patterns", JSONArray.of(JSONObject.of("objects", JSONArray.of(object)))));
        step.put("output", output);
        JSONObject dsl = JSONObject.of("answer", JSONObject.of("steps", JSONArray.of(step)));
        Object[] injected = DslPermissionUtil.addRowPermission(JSONArray.of(dsl).toJSONString(),
                List.of(LEAD_CLASS), permission);
        String result = adapter().executeDsl(JSONArray.of(injected[0]).toJSONString(), "e2e", null, new ArrayList<>());
        return JSON.parseArray(result).getJSONObject(0).getJSONArray("answer");
    }

    static final String MINE_OR_REGION = condition("{'operator':'logic','or':["
            + "{'field':'owner','operator':'=','value':'{{account.userName}}'},"
            + "{'field':'region','operator':'in','value':'{{principal.region}}'}]}");

    static final Consumer<OrganizationWorld> NO_REGION = regions();

    /** emp3's region attribute replaced by the given values (none clears it). */
    public static Consumer<OrganizationWorld> regions(String... values) {
        return w -> w.customAttr("emp3", "A", "region", values);
    }

    @Test
    void severalParametersAndFixedValuesCombineInOneCondition() throws Exception {
        assertEquals(Set.of("L1", "L2", "L4"), ids(granted(MINE_OR_REGION, w -> {})));
        assertEquals(Set.of("L1"), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'owner','operator':'=','value':'{{account.userName}}'},"
                + "{'field':'region','operator':'in','value':'{{principal.region}}'}]}"), w -> {})));
        // A fixed value and a parameter in one list, and a parameter inside LIKE text.
        assertEquals(Set.of("L1", "L2", "L5", "L6"), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'region','operator':'in','value':['华南','{{account.notes}}']}]}"),
                w -> user(w, "emp3").setNotes("华东"))));
        assertEquals(Set.of("L1", "L5"), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'supporters','operator':'like','value':'%{{account.userName}}%'}]}"), w -> {})));
        // NOT with a present value excludes the region, as the engine evaluates it.
        assertEquals(Set.of("L3", "L4", "L5", "L6", "L7"), ids(granted(condition("{'operator':'logic','not':["
                + "{'field':'region','operator':'in','value':'{{principal.region}}'}]}"), w -> {})));
    }

    @Test
    void aMissingValueKeepsOtherTrueBranchesAndNeverGrantsThroughAndOrNot() throws Exception {
        assertEquals(Set.of("L1", "L4"), ids(granted(MINE_OR_REGION, NO_REGION)));
        assertEquals(Set.of(), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'owner','operator':'=','value':'{{account.userName}}'},"
                + "{'field':'region','operator':'in','value':'{{principal.region}}'}]}"), NO_REGION)));
        assertEquals(Set.of(), ids(granted(condition("{'operator':'logic','not':["
                + "{'field':'region','operator':'in','value':'{{principal.region}}'}]}"), NO_REGION)));
        assertEquals(Set.of("L1", "L4"), ids(granted(condition("{'operator':'logic','or':["
                + "{'operator':'logic','not':[{'field':'region','operator':'in','value':'{{principal.region}}'}]},"
                + "{'field':'owner','operator':'=','value':'{{account.userName}}'}]}"), NO_REGION)));
        // not (unknown and owner = 甲): true exactly where owner = 甲 is false, as SQL decides.
        assertEquals(Set.of("L2", "L3", "L5", "L6", "L7"), ids(granted(condition("{'operator':'logic','not':["
                + "{'operator':'logic','and':["
                + "{'field':'region','operator':'in','value':'{{principal.region}}'},"
                + "{'field':'owner','operator':'=','value':'{{account.userName}}'}]}]}"), NO_REGION)));
        // A missing element of a list keeps the other elements, as "x in (a, NULL)" does.
        assertEquals(Set.of("L5", "L6"), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'region','operator':'in','value':['华南','{{account.email}}']}]}"), NO_REGION)));
        // An empty account value never turns LIKE into "%%".
        assertEquals(Set.of(), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'supporters','operator':'like','value':'%{{account.userName}}%'}]}"),
                w -> user(w, "emp3").setUserName("  "))));
    }

    @Test
    void valuesAreBoundAsDataAndEscapedTextStaysLiteral() throws Exception {
        // The user's name looks like a reference; it is matched as text, never resolved to the login code.
        assertEquals(Set.of("L6"), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'supporters','operator':'like','value':'%{{account.userName}}%'}]}"),
                w -> user(w, "emp3").setUserName("{{account.loginCode}}"))));
        // \{{ in a fixed value is the literal text {{.
        assertEquals(Set.of("L7"), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'owner','operator':'=','value':'\\\\{{account.userName}}'}]}"), w -> {})));
    }

    static final String SUPPORTER_CONTAINS = condition("{'operator':'logic','and':["
            + "{'field':'supporters','operator':'like','value':'%{{account.userName}}%'}]}");

    static Consumer<OrganizationWorld> named(String userName) {
        return w -> user(w, "emp3").setUserName(userName);
    }

    @Test
    void likeWildcardCharactersInAValueAreMatchedLiterally() throws Exception {
        assertEquals(Set.of("L9"), ids(granted(SUPPORTER_CONTAINS, named("%"))), "% is not a wildcard");
        assertEquals(Set.of("L9"), ids(granted(SUPPORTER_CONTAINS, named("a_b"))), "_ does not match c");
        assertEquals(Set.of("L9"), ids(granted(SUPPORTER_CONTAINS, named("y\\z"))), "a backslash is itself");
        assertEquals(Set.of("L9"), ids(granted(SUPPORTER_CONTAINS, named("_"))), "only the list holding a _");
        // Several values in one pattern, and the template's own wildcards still apply.
        assertEquals(Set.of("L9"), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'supporters','operator':'like','value':'{{account.userName}}_{{account.notes}}%'}]}"),
                w -> { user(w, "emp3").setUserName("a_b"); user(w, "emp3").setNotes("x%y"); })));
        assertEquals(Set.of(), ids(granted(condition("{'operator':'logic','and':["
                + "{'field':'supporters','operator':'like','value':'{{account.userName}}_{{account.notes}}%'}]}"),
                w -> { user(w, "emp3").setUserName("a_b"); user(w, "emp3").setNotes("x_y"); })));
    }

    /** Every lead whose supporters column holds a value. */
    static final Set<String> WITH_SUPPORTERS = Set.of("L1", "L2", "L3", "L5", "L6", "L8", "L9", "L10", "L11", "L12",
            "L13", "L14");

    static Set<String> without(Set<String> all, String... ids) {
        Set<String> rest = new TreeSet<>(all);
        rest.removeAll(Set.of(ids));
        return rest;
    }

    @Test
    void aConditionsOwnEscapeCharacterKeepsItsMeaningThroughSaveBindingAndExecution() throws Exception {
        String fixed = condition("{'operator':'logic','and':["
                + "{'field':'supporters','operator':'like','value':'%a!_b%','escape':'!'}]}");
        OrganizationWorld.staffed().rowRules.validate("lead", fixed, "A");
        assertEquals(Set.of("L9"), ids(granted(fixed, w -> {})));
        assertEquals(without(WITH_SUPPORTERS, "L9"), ids(granted(condition("{'operator':'logic','not':["
                + "{'field':'supporters','operator':'like','value':'%a!_b%','escape':'!'}]}"), w -> {})));
        // With parameters the template's own escape character is the one values are escaped with.
        String bound = condition("{'operator':'logic','and':["
                + "{'field':'supporters','operator':'like','value':'%{{account.userName}}%','escape':'!'}]}");
        assertEquals(Set.of("L9"), ids(granted(bound, named("a_b"))));
        assertEquals(Set.of("L9"), ids(granted(bound, named("y\\z"))));
        assertEquals(without(WITH_SUPPORTERS, "L9"), ids(granted(condition("{'operator':'logic','not':["
                + "{'field':'supporters','operator':'like','value':'%{{account.userName}}%','escape':'!'}]}"),
                named("a_b"))));
        assertEquals(without(WITH_SUPPORTERS, "L9"), ids(granted(condition("{'operator':'logic','not':["
                + "{'field':'supporters','operator':'like','value':'%{{account.userName}}%'}]}"), named("%"))));
    }

    @Test
    void anEscapeOtherThanOneCharacterOfALikeIsRejectedWhenSaved() throws Exception {
        ParameterizedRowPermissionSvc rules = OrganizationWorld.staffed().rowRules;
        for (String leaf : List.of(
                "{'field':'supporters','operator':'like','value':'%a%','escape':''}",
                "{'field':'supporters','operator':'like','value':'%a%','escape':'!!'}",
                "{'field':'supporters','operator':'like','value':'%a%','escape':1}",
                "{'field':'supporters','operator':'=','value':'a','escape':'!'}",
                "{'field':'supporters','operator':'like','value':'%{{account.userName}}%','escape':'!!'}")) {
            ServiceException error = assertThrows(ServiceException.class,
                    () -> rules.validate("lead", condition("{'operator':'logic','and':[" + leaf + "]}"), "A"), leaf);
            assertTrue(error.getMessage().contains("escape is one character"), error.getMessage());
        }
        ServiceException dangling = assertThrows(ServiceException.class, () -> rules.validate("lead", condition(
                "{'operator':'logic','and':[{'field':'supporters','operator':'like',"
                        + "'value':'%!{{account.userName}}%','escape':'!'}]}"), "A"));
        assertTrue(dangling.getMessage().contains("unpaired escape character !"), dangling.getMessage());
    }

    /** The manuals' exact supporter list condition: the whole value, or first, middle or last between 、. */
    public static final String SUPPORTER_LISTED = condition("{'operator':'logic','or':["
            + "{'field':'supporters','operator':'=','value':'{{account.userName}}'},"
            + "{'field':'supporters','operator':'like','value':'{{account.userName}}、%'},"
            + "{'field':'supporters','operator':'like','value':'%、{{account.userName}}、%'},"
            + "{'field':'supporters','operator':'like','value':'%、{{account.userName}}'}]}");

    /** 用户属性行权限操作手册, section 3. */
    static final String MANUAL_EXAMPLE = """
            {"operator":"logic","or":[
              {"field":"owner","operator":"=","value":"{{account.userName}}"},
              {"operator":"logic","and":[
                {"field":"region","operator":"in","value":"{{principal.负责区域}}"},
                {"operator":"logic","or":[
                  {"field":"supporters","operator":"=","value":"{{account.userName}}"},
                  {"field":"supporters","operator":"like","value":"{{account.userName}}、%"},
                  {"field":"supporters","operator":"like","value":"%、{{account.userName}}、%"},
                  {"field":"supporters","operator":"like","value":"%、{{account.userName}}"}]}]}]}""";

    @Test
    void anExactSupporterListMatchesWholeNamesOnly() throws Exception {
        assertEquals(Set.of("L11", "L12", "L13", "L14"), ids(granted(SUPPORTER_LISTED, named("张三"))),
                "张三 at the end, middle, alone and first, never 张三丰");
        assertEquals(Set.of("L10"), ids(granted(SUPPORTER_LISTED, named("张三丰"))));
        assertEquals(Set.of("L10", "L11"), ids(granted(SUPPORTER_LISTED, named("李四"))));
        assertEquals(Set.of("L12", "L14"), ids(granted(SUPPORTER_LISTED, named("王五"))));
        // The manual's whole example, verbatim: own records, or listed as a supporter within the user's regions.
        assertEquals(Set.of("L1", "L4", "L5"), ids(granted(MANUAL_EXAMPLE,
                w -> w.customAttr("emp3", "A", "负责区域", "华东", "华南"))),
                "own L1 and L4 (华北, outside the regions); listed L5 in 华南");
        assertEquals(Set.of("L1", "L4"), ids(granted(MANUAL_EXAMPLE, w -> {})), "without regions: own records only");
    }

    @Test
    void theConditionFiltersBeforeCountingGroupingAndPaging() throws Exception {
        UserDataPermission permission = granted(MINE_OR_REGION, NO_REGION);

        JSONObject count = field("id", "cnt");
        count.put("function", "count");
        JSONObject groupBy = JSONObject.of("fields", JSONArray.of(JSONObject.of("variable", "l", "field", "region")));
        Map<String, Integer> counts = new HashMap<>();
        for (Object row : run(permission, JSONArray.of(count, field("region", "region")), groupBy, null, null)) {
            counts.put(((JSONObject) row).getString("region"), ((JSONObject) row).getIntValue("cnt"));
        }
        assertEquals(Map.of("华东", 1, "华北", 1), counts);

        JSONObject sort = JSONObject.of("fields", JSONArray.of(JSONObject.of("field", "amount", "order", "desc")));
        JSONArray top = run(permission, JSONArray.of(field("id", "id"), field("amount", "amount")), null, sort,
                JSONObject.of("count", 1, "offset", 0));
        assertEquals(1, top.size());
        assertEquals("L4", top.getJSONObject(0).getString("id"), "the page is taken from the permitted rows only");
    }

    @Test
    void aManagerGetsEachMembersWholeConditionNeverAMixOfTwoMembers() throws Exception {
        OrganizationWorld w = OrganizationWorld.staffed();
        user(w, "emp1").setUserName("甲");
        user(w, "emp2").setUserName("乙");
        w.attr("emp1", "华东");
        w.attr("emp2", "华北");
        w.role("leadRole", "A");
        w.dataPolicy("leadPolicy", "A", "leadRole", "lead", condition("{'operator':'logic','and':["
                + "{'field':'region','operator':'in','value':'{{principal.region}}'},"
                + "{'field':'owner','operator':'=','value':'{{account.userName}}'}]}"), "{\"amount\":1}");
        w.grant("subtree", "sales", "leadRole", "A");

        assertEquals(Set.of("L1", "L3"), ids(w.view("boss").effectiveDataPermission()),
                "华东+甲 and 华北+乙, never 华东+乙 or 华北+甲");
        assertEquals(Set.of("L1"), ids(w.view("emp1").effectiveDataPermission()));
        assertEquals(Set.of("L3"), ids(w.view("emp2").effectiveDataPermission()));

        w.attr("emp2", "华东");
        assertEquals(Set.of("L1", "L2"), ids(w.view("boss").effectiveDataPermission()));
        w.organization.removeMembership("emp2", "east", "A");
        assertEquals(Set.of("L1"), ids(w.view("boss").effectiveDataPermission()));
    }

    @Test
    void savingRejectsWrongTypesReferencesAndStructureWithTheirLocation() throws Exception {
        ParameterizedRowPermissionSvc rules = OrganizationWorld.staffed().rowRules;
        Map<String, String> invalid = Map.of(
                "{'operator':'logic','or':[{'field':'owner','operator':'=','value':'x'},"
                        + "{'field':'region','operator':'like','value':'%{{principal.region}}%'}]}",
                "or[1] (field region): {{principal.region}} is an array and cannot be placed inside text",
                "{'operator':'logic','and':[{'field':'region','operator':'=','value':'{{principal.region}}'}]}",
                "and[0] (field region): {{principal.region}} is an array and can only be the whole value of an in",
                "{'operator':'logic','and':[{'field':'region','operator':'in','value':['{{principal.region}}']}]}",
                "cannot be a list element",
                "{'operator':'logic','and':[{'field':'owner','operator':'=','value':'{{acount.userName}}'}]}",
                "{{acount.userName}} is not a parameter",
                "{'operator':'logic','and':[{'field':'owner','operator':'=','value':'{{account.userName'}]}",
                "has no }}",
                "{'operator':'logic','and':[{'field':'amount','operator':'=','value':'{{account.id}}'}]}",
                "string (varchar/text) field",
                "{'operator':'logic','not':[{'field':'owner','operator':'=','value':'a'},"
                        + "{'field':'owner','operator':'=','value':'b'}]}",
                "not takes exactly one condition",
                "{'operator':'logic','and':[{'field':'owner','operator':'=','value':{'source':'account','attribute':'id'}}]}",
                "cannot be an object",
                "{'operator':'logic','and':[{'field':'owner','operator':'like','value':'%\\\\\\\\{{account.userName}}%'}]}",
                "ends with an unpaired");
        invalid.forEach((rule, message) -> {
            ServiceException error = assertThrows(ServiceException.class,
                    () -> rules.validate("lead", condition(rule), "A"), rule);
            assertTrue(error.getMessage().contains(message), error.getMessage());
        });
        // Text that only looks like a reference is valid once escaped, and is never a parameter.
        assertDoesNotThrow(() -> rules.validate("lead", condition(
                "{'operator':'logic','and':[{'field':'amount','operator':'=','value':'\\\\{{account.id}}'}]}"), "A"));
    }

    @Test
    void orgInUsesEachCoveredMembersOwnOrganizations() throws Exception {
        var w = OrganizationWorld.staffed();
        w.units.records().forEach(unit -> unit.setCode(Map.of("sales", "华东", "east", "华北").getOrDefault(unit.getId(), unit.getCode())));
        user(w, "emp1").setUserName("甲");
        user(w, "emp2").setUserName("乙");
        String rule = condition("{'operator':'logic','and':[{'field':'region','operator':'in','value':'{{org.self}}'},"
                + "{'field':'owner','operator':'=','value':'{{account.userName}}'}]}");
        w.role("leadRole","A");
        w.dataPolicy("org-leads","A","leadRole","lead",rule,"{\"amount\":1}");
        w.grant("subtree","sales","leadRole","A");
        assertEquals(Set.of("L1","L3"), ids(w.view("boss").effectiveDataPermission()));
        assertEquals(Set.of("L1"), ids(w.view("emp1").effectiveDataPermission()));
        assertEquals(Set.of("L3"), ids(w.view("emp2").effectiveDataPermission()));
        assertEquals(Set.of(), ids(granted(condition("{'operator':'logic','and':[{'field':'region',"
                + "'operator':'in','value':'{{org.self}}'}]}"), unchanged -> {})));
    }

}
