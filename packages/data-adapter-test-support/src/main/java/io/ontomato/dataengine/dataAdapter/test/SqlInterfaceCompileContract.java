package io.ontomato.dataengine.dataAdapter.test;

import static org.junit.jupiter.api.Assertions.assertTrue;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dataAdapter.DataAdapter;
import io.ontomato.dataengine.dataAdapter.DslRowLimit;
import java.lang.reflect.Method;
import java.util.Map;

/** Dialect-independent compile checks for SQL adapters that implement source-local Interface unions. */
public final class SqlInterfaceCompileContract {

  private SqlInterfaceCompileContract() {
  }

  public static void verify(DataAdapter adapter, InterfaceReadContract.Fixture fixture) throws Exception {
    assertTrue(adapter.supportsInterfaceReads(), adapter.getClass().getSimpleName());
    JSONObject model = fixture.model();

    String unionSql = invokeToSql(adapter, model, """
        {
          "problem":"Facilities",
          "answer":{"steps":[{
            "graph":{"patterns":[{"objects":[
              {"idx":0,"variable":"facility","class":"Facility"}
            ]}]},
            "output":{"to_user":true,
              "fields":[
                {"variable":"facility","field":"__ontomato_class","as":"class"},
                {"variable":"facility","field":"__ontomato_key","as":"key"},
                {"variable":"facility","field":"name","as":"name"}
              ],
              "sort":{"fields":[{"variable":"facility","field":"name","order":"asc"}]}
            }
          }]}
        }
        """);
    String lower = unionSql.toLowerCase();
    assertTrue(lower.contains("union all"), unionSql);
    assertTrue(unionSql.contains(fixture.airportClass()), unionSql);
    assertTrue(unionSql.contains(fixture.plantClass()), unionSql);
    assertTrue(unionSql.contains("__ontomato_class"), unionSql);
    assertTrue(unionSql.contains("__ontomato_key"), unionSql);
    assertTrue(unionSql.contains("__if_impl_0"), unionSql);
    assertTrue(unionSql.contains("__if_impl_1"), unionSql);

    String relationSql = invokeToSql(adapter, model, """
        {
          "problem":"Facilities and alerts",
          "answer":{"steps":[{
            "graph":{"patterns":[{
              "objects":[
                {"idx":0,"variable":"facility","class":"Facility"},
                {"idx":1,"variable":"alert","class":"%s"}
              ],
              "relationship":[
                {"from":0,"to":1,"type":["facility_has_alert"],"min_hops":1,"max_hops":1}
              ]
            }]},
            "output":{"to_user":true,
              "fields":[
                {"variable":"facility","field":"__ontomato_class","as":"class"},
                {"variable":"alert","field":"id","as":"alert_id"}
              ]
            }
          }]}
        }
        """.formatted(fixture.alertClass()));
    assertTrue(relationSql.contains("__if_rel_0"), relationSql);
    assertTrue(relationSql.contains(fixture.airportClass()), relationSql);
    assertTrue(relationSql.contains(fixture.plantClass()), relationSql);
    assertTrue(relationSql.contains(fixture.alertForeignKey()), relationSql);
    assertTrue(relationSql.contains("__to_key"), relationSql);
  }

  private static String invokeToSql(
      DataAdapter adapter, Map<String, Object> model, String dsl) throws Exception {
    Method method = adapter.getClass().getDeclaredMethod(
        "toSql", JSONObject.class, Map.class, DslRowLimit.Tracker.class);
    method.setAccessible(true);
    return (String) method.invoke(adapter, JSON.parseObject(dsl), model, new DslRowLimit.Tracker());
  }
}
