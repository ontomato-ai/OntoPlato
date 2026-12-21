package io.ontomato.dataengine.panelreads;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.dataAdapter.DslGrammarValidator;
import io.ontomato.dataengine.service.AdminService;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;
import io.ontomato.dataengine.service.OntologyQueryService;
import io.ontomato.dataengine.service.QueryAccessService.Access;
import io.ontomato.dataengine.service.QueryAccessService.GrantUser;
import io.ontomato.dataengine.service.QueryPermissions;
import io.ontomato.dataengine.service.QuerySourceAnalysis;
import io.ontomato.dataengine.service.authorization.AuthorizationService.CredentialLimit;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import io.ontomato.dataengine.service.authorization.AuthorizationService.VerifiedIdentity;
import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;

class InterfaceReadPanelReadsTest {

  private final AdminService admin = mock(AdminService.class);
  private final OntologyQueryService ontology = mock(OntologyQueryService.class);
  private final InterfaceReadPanelReads configuration = new InterfaceReadPanelReads();
  private final Access access = new Access(
      new GrantUser("member", "domain"), fullPermission(), null, null, null);
  private final SubjectContext subject = new SubjectContext(
      new VerifiedIdentity("domain", "member", CredentialLimit.UNRESTRICTED),
      null, Map.of(), Set.of(), Set.of());

  @BeforeEach
  void wire() {
    when(admin.getJSONRule("domain")).thenReturn(visibleRule());
  }

  @Test
  void interfaceQueryBuildsOneSourceLevelDslAndMapsConcreteIdentityIntoPanelRecords() throws Exception {
    when(ontology.rule(access)).thenReturn(visibleRule());
    when(ontology.execute(any(JSONObject.class), eq(access))).thenReturn(Map.of(
        "data", java.util.List.of(Map.of("answer", java.util.List.of(
            JSONObject.of("__ontomato_class", "airport", "__ontomato_key", "PVG",
                "name", "Pudong", "code", "PVG"),
            JSONObject.of("__ontomato_class", "plant", "__ontomato_key", "P1",
                "name", "Plant One", "code", "P1"))))));

    WorkbenchPanelRead.Query query = (WorkbenchPanelRead.Query) configuration
        .interfacePanelReads(admin, ontology)
        .resolve(subject, "Facility", "query");
    WorkbenchPanelRead.ValueResult result = (WorkbenchPanelRead.ValueResult) query.handler().read(
        access,
        Map.of(
            "search", "Pudong",
            "page", Map.of("number", 1, "size", 1),
            "sort", Map.of("field", "name", "order", "desc")),
        "en");

    ArgumentCaptor<JSONObject> dslCapture = ArgumentCaptor.forClass(JSONObject.class);
    verify(ontology).execute(dslCapture.capture(), eq(access));
    var definitions = OntologyInterfaceRegistry.readTypes(visibleRule());
    DslGrammarValidator.validate(dslCapture.getValue(), definitions);
    var analysis = QuerySourceAnalysis.fromDsl(dslCapture.getValue(), definitions, Map.of());
    QueryPermissions.authorizeInputs(analysis, fullPermission(), definitions);
    JSONObject object = dslCapture.getValue().getJSONObject("answer").getJSONArray("steps")
        .getJSONObject(0).getJSONObject("graph").getJSONArray("patterns").getJSONObject(0)
        .getJSONArray("objects").getJSONObject(0);
    assertEquals("Facility", object.getString("class"));
    assertTrue(object.getJSONObject("conditions").toJSONString().contains("Pudong"));
    JSONObject output = dslCapture.getValue().getJSONObject("answer").getJSONArray("steps")
        .getJSONObject(0).getJSONObject("output");
    assertEquals(2, output.getJSONObject("limit").getIntValue("count"));
    String sort = output.getJSONObject("sort").getJSONArray("fields").toJSONString();
    assertTrue(sort.contains("\"field\":\"name\""), sort);
    assertTrue(sort.contains("__ontomato_class"), sort);
    assertTrue(sort.contains("__ontomato_key"), sort);

    JSONObject payload = (JSONObject) result.payload();
    assertEquals(1, payload.getJSONArray("rows").size());
    assertTrue(payload.getBooleanValue("hasMore"));
    JSONObject row = payload.getJSONArray("rows").getJSONObject(0);
    assertEquals("airport", row.getString("className"));
    assertEquals("PVG", row.getString("primaryKey"));
    assertEquals("Facility", row.getString("interfaceName"));
    assertEquals("Pudong", row.getJSONObject("fields").getString("name"));
    assertEquals("Name", payload.getJSONObject("fieldLabels").getString("name"));
    assertEquals(java.util.List.of("airport", "plant"), result.sourceObjectTypes());
  }

  @Test
  void interfaceReadsOnlyResolveTheBuiltInQuery() {
    DynamicWorkbenchRead reads = configuration.interfacePanelReads(admin, ontology);

    assertEquals("query", reads.resolve(subject, "Facility", "query").name());
    assertEquals(null, reads.resolve(subject, "Facility", "listActive"));
  }

  private static UserDataPermission fullPermission() {
    UserDataPermission permission = new UserDataPermission();
    permission.setFullData(true);
    return permission;
  }

  private static Map<String, Object> visibleRule() {
    return JSON.parseObject("""
        {
          "classDef": [
            {"className": "airport", "attrs": [{"name": "id", "type": "varchar", "primaryKey": true}]},
            {"className": "plant", "attrs": [{"name": "id", "type": "varchar", "primaryKey": true}]}
          ],
          "relationship_rule": {},
          "interfaceDefs": [{
            "name": "Facility",
            "attrs": [
              {"name": "code", "type": "varchar", "showName": "Code"},
              {"name": "name", "type": "varchar", "showName": "Name"}
            ]
          }],
          "interfaceImplementations": [
            {"interface": "Facility", "className": "airport", "attributes": {"code": "id", "name": "id"}},
            {"interface": "Facility", "className": "plant", "attributes": {"code": "id", "name": "id"}}
          ]
        }
        """);
  }

}
