package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.config.BusinessConfig;
import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.config.multisource.ClassRoute;
import io.ontomato.dataengine.config.multisource.DataSourceEntry;
import io.ontomato.dataengine.config.multisource.MultiDataSourceDefinition;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;
import io.ontomato.dataengine.dao.JSONRuleDao;
import io.ontomato.dataengine.dataAdapter.DataAdapterRegistry;
import io.ontomato.dataengine.dataAdapter.FakeDataAdapterProvider;
import io.ontomato.dataengine.service.BusinessConfigService;
import java.util.ArrayList;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

class AdminInterfaceDeploymentTest {

  @Test
  void rejectsInterfaceImplementationsRoutedToDifferentSources() {
    AdminServiceImpl service = service(definition("crm", "backup"), providers(true));

    IllegalArgumentException error = assertThrows(IllegalArgumentException.class, () ->
        ReflectionTestUtils.invokeMethod(
            service, "validateOntologyInterfaces", rule(), "domain"));

    assertTrue(error.getMessage().contains("must use one adapter source"), error.getMessage());
  }

  @Test
  void rejectsAnUnsupportedAdapterWhenTheOntologyIsSaved() {
    AdminServiceImpl service = service(definition("m3", "m3"), providers(false));

    IllegalArgumentException error = assertThrows(IllegalArgumentException.class, () ->
        ReflectionTestUtils.invokeMethod(
            service, "validateOntologyInterfaces", rule(), "domain"));

    assertTrue(error.getMessage().contains("does not support Interface reads"), error.getMessage());
  }

  @Test
  void acceptsSameSourceImplementationsWhenTheAdapterSupportsInterfaceReads() {
    AdminServiceImpl service = service(definition("crm", "crm"), providers(true));

    assertDoesNotThrow(() -> ReflectionTestUtils.invokeMethod(
        service, "validateOntologyInterfaces", rule(), "domain"));
  }

  @Test
  void acceptsIncomingRelationshipMappingWhenConcreteEndpointsMatchTheContract() {
    AdminServiceImpl service = service(definition("crm", "crm"), providers(true));

    assertDoesNotThrow(() -> ReflectionTestUtils.invokeMethod(
        service, "validateOntologyInterfaces", incomingRule("plant", "airport"), "domain"));
  }

  @Test
  void rejectsIncomingRelationshipMappingWhenConcreteEndpointsAreReversed() {
    AdminServiceImpl service = service(definition("crm", "crm"), providers(true));

    IllegalArgumentException error = assertThrows(IllegalArgumentException.class, () ->
        ReflectionTestUtils.invokeMethod(
            service, "validateOntologyInterfaces", incomingRule("airport", "plant"), "domain"));

    assertTrue(error.getMessage().contains("direction does not match Interface contract"), error.getMessage());
  }

  private static AdminServiceImpl service(
      MultiDataSourceDefinition definition, DataAdapterRegistry registry) {
    BusinessConfig config = new BusinessConfig();
    config.setDataAdapter("multi");
    config.setMultiDataSource(definition);
    BusinessConfigService configs = mock(BusinessConfigService.class);
    when(configs.get("domain")).thenReturn(config);
    JSONRuleDao rules = mock(JSONRuleDao.class);
    AdminServiceImpl service = new AdminServiceImpl();
    ReflectionTestUtils.setField(service, "jsonRuleDao", rules);
    ReflectionTestUtils.setField(service, "businessConfigService", configs);
    ReflectionTestUtils.setField(service, "dataAdapterRegistry", registry);
    return service;
  }

  private static DataAdapterRegistry providers(boolean supportsInterfaces) {
    return new DataAdapterRegistry(List.of(
        new InterfaceAwareProvider("postgresql", "PostgreSQL", supportsInterfaces),
        new InterfaceAwareProvider("m3", "M3", supportsInterfaces)),
        new DataRagConfig(), new JdbcProps());
  }

  private static final class InterfaceAwareProvider extends FakeDataAdapterProvider {
    private final boolean supportsInterfaces;

    InterfaceAwareProvider(String type, String label, boolean supportsInterfaces) {
      super(type, label, List.of("url", "user", "password"));
      this.supportsInterfaces = supportsInterfaces;
    }

    @Override
    public boolean supportsInterfaceReads() {
      return supportsInterfaces;
    }
  }

  private static MultiDataSourceDefinition definition(String airportSource, String plantSource) {
    MultiDataSourceDefinition definition = new MultiDataSourceDefinition();
    definition.setDataSources(new ArrayList<>(List.of(
        source("crm", "postgresql"),
        source("backup", "postgresql"),
        source("m3", "m3"))));
    definition.setClasses(new ArrayList<>(List.of(
        route("airport", airportSource),
        route("plant", plantSource))));
    definition.setRelationships(new ArrayList<>());
    return definition;
  }

  private static DataSourceEntry source(String id, String type) {
    DataSourceEntry source = new DataSourceEntry();
    source.setId(id);
    source.setLabel(id);
    source.setAdapterType(type);
    return source;
  }

  private static ClassRoute route(String className, String sourceId) {
    ClassRoute route = new ClassRoute();
    route.setForOntoMap(className);
    route.setSourceId(sourceId);
    return route;
  }

  private static JSONObject rule() {
    return JSON.parseObject("""
        {
          "classDef": [
            {"className": "airport", "attrs": [{"name": "name", "type": "varchar"}]},
            {"className": "plant", "attrs": [{"name": "name", "type": "varchar"}]}
          ],
          "relationship_rule": {},
          "interfaceDefs": [{
            "name": "Facility",
            "attrs": [{"name": "name", "type": "varchar", "required": true}]
          }],
          "interfaceImplementations": [
            {"interface": "Facility", "className": "airport", "attributes": {"name": "name"}},
            {"interface": "Facility", "className": "plant", "attributes": {"name": "name"}}
          ]
        }
        """);
  }

  private static JSONObject incomingRule(String fromClass, String toClass) {
    return JSON.parseObject("""
        {
          "classDef": [
            {"className": "airport", "attrs": [{"name": "name", "type": "varchar"}]},
            {"className": "plant", "attrs": [{"name": "name", "type": "varchar"}]}
          ],
          "relationship_rule": {
            "plant_has_airport": {
              "fromclass": "%s",
              "fromField": "id",
              "toclass": "%s",
              "toField": "id"
            }
          },
          "interfaceDefs": [{
            "name": "Facility",
            "attrs": [{"name": "name", "type": "varchar", "required": true}],
            "relationships": [{
              "name": "hasAirport",
              "target": {"kind": "class", "name": "plant"},
              "direction": "incoming",
              "cardinality": "one",
              "required": false
            }]
          }],
          "interfaceImplementations": [
            {
              "interface": "Facility",
              "className": "airport",
              "attributes": {"name": "name"},
              "relationships": {
                "hasAirport": {
                  "relation": "plant_has_airport",
                  "targetClass": "plant"
                }
              }
            },
            {"interface": "Facility", "className": "plant", "attributes": {"name": "name"}}
          ]
        }
        """.formatted(fromClass, toClass));
  }
}
