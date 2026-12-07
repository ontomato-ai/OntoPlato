package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.*;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

/**
 * What M3 forwards to aisearch.js, whose handling of a like escape character is unverified: a pattern goes out
 * unescaped only when that keeps its meaning, and is otherwise refused before anything is sent.
 */
class M3ConditionsForAisearchTest {

    static JSONArray dsl(String properties) {
        return JSON.parseArray(("[{'answer':{'steps':[{'graph':{'patterns':[{'objects':[{'class':'lead','variable':'l',"
                + "'conditions':{'properties':" + properties + "}}]}]}}]}}]").replace('\'', '"'));
    }

    static JSONObject properties(JSONArray dsl) {
        return dsl.getJSONObject(0).getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
                .getJSONObject("graph").getJSONArray("patterns").getJSONObject(0).getJSONArray("objects")
                .getJSONObject(0).getJSONObject("conditions").getJSONObject("properties");
    }

    @Test
    void anEscapedPatternWithoutEscapedWildcardsGoesOutAsThePlainPattern() {
        JSONArray dsl = dsl("{'operator':'logic','or':[{'field':'supporters','operator':'like','value':'%张\\\\三、%',"
                + "'escape':'\\\\'},{'field':'owner','operator':'like','value':'a_b%'}]}");

        M3Adapter.conditionsForAisearch(dsl);

        JSONArray or = properties(dsl).getJSONArray("or");
        // An escaped ordinary character is just that character.
        assertEquals("%张三、%", or.getJSONObject(0).getString("value"));
        assertFalse(or.getJSONObject(0).containsKey("escape"));
        // A pattern without an escape character is sent unchanged.
        assertEquals("a_b%", or.getJSONObject(1).getString("value"));
    }

    @Test
    void anEscapedWildcardCharacterIsRefusedInsteadOfBecomingAWildcard() {
        // Literal %, _ and \ (aisearch's own escape handling is unverified) are all refused.
        for (String value : new String[] { "%\\\\%%", "\\\\_", "%张\\\\\\\\三%" }) {
            JSONArray dsl = dsl("{'operator':'logic','and':[{'field':'supporters','operator':'like','value':'" + value
                    + "','escape':'\\\\'}]}");
            DslContractViolationException error = assertThrows(DslContractViolationException.class,
                    () -> M3Adapter.conditionsForAisearch(dsl));
            assertEquals(DslContractViolationException.Code.UNSUPPORTED_CONSTRUCT, error.getViolations().get(0).getCode());
        }
    }

    @Test
    void notMustNegateExactlyOneCondition() {
        JSONArray dsl = dsl("{'operator':'logic','not':[{'field':'a','operator':'=','value':'1'},"
                + "{'field':'b','operator':'=','value':'2'}]}");
        assertThrows(DslContractViolationException.class, () -> M3Adapter.conditionsForAisearch(dsl));
    }

    @Test
    void m3DeclaresTimeseriesSupportAndUsesSharedTextRewrite() {
        M3Adapter adapter = new M3Adapter(new DataAdapterConnection(), null, null);
        assertTrue(adapter.supportsTimeseriesCondition());
        assertFalse(adapter.handlesTextCondition());

        String textDsl = "[{\"answer\":{\"steps\":[{\"graph\":{\"patterns\":[{\"objects\":[{\"class\":\"/lead\",\"variable\":\"l\","
                + "\"conditions\":{\"text\":{\"fields\":[\"title\",\"bio\"],\"query\":\"pump\",\"operator\":\"match\",\"boost\":1.0}}}]}]}}]}}]";
        String prepared = DslAdapterExecution.prepare(adapter, textDsl);
        JSONObject conditions = JSON.parseArray(prepared).getJSONObject(0)
                .getJSONObject("answer").getJSONArray("steps").getJSONObject(0)
                .getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
                .getJSONArray("objects").getJSONObject(0).getJSONObject("conditions");
        assertFalse(conditions.containsKey("text"));
        assertEquals(2, conditions.getJSONObject("properties").getJSONArray("or").size());
        assertEquals("%pump%", conditions.getJSONObject("properties").getJSONArray("or").getJSONObject(0).getString("value"));
    }
}
