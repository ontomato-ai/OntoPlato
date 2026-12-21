package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertDoesNotThrow;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

class AdminInterfaceReferenceTest {

  private final CoreAssetProductReferences products = mock(CoreAssetProductReferences.class);
  private AdminServiceImpl service;

  @BeforeEach
  void wire() {
    service = new AdminServiceImpl();
    ReflectionTestUtils.setField(service, "productReferences", products);
  }

  @Test
  void blocksChangingAnInterfaceBoundByAProduct() {
    JSONObject previous = rule("varchar");
    JSONObject current = rule("text");
    when(products.isReferenced("domain", Asset.INTERFACE, "Facility")).thenReturn(true);

    IllegalArgumentException error = assertThrows(
        IllegalArgumentException.class,
        () -> ReflectionTestUtils.invokeMethod(
            service, "validateInterfaceReferences", previous, current, "domain"));

    assertTrue(error.getMessage().contains("Interface is referenced by a product"));
  }

  @Test
  void leavesAnUnchangedReferencedInterfaceAlone() {
    when(products.isReferenced("domain", Asset.INTERFACE, "Facility")).thenReturn(true);

    assertDoesNotThrow(() -> ReflectionTestUtils.invokeMethod(
        service, "validateInterfaceReferences", rule("varchar"), rule("varchar"), "domain"));
  }

  @Test
  void allowsChangingAnInterfaceThatNoProductReferences() {
    JSONObject previous = rule("varchar");
    JSONObject current = rule("text");
    when(products.isReferenced("domain", Asset.INTERFACE, "Facility")).thenReturn(false);

    assertDoesNotThrow(() -> ReflectionTestUtils.invokeMethod(
        service, "validateInterfaceReferences", previous, current, "domain"));
  }

  private static JSONObject rule(String type) {
    return JSON.parseObject("""
        {
          "classDef": [{"className": "airport", "attrs": [{"name": "id", "type": "varchar", "primaryKey": true}]}],
          "relationship_rule": {},
          "interfaceDefs": [{
            "name": "Facility",
            "attrs": [{"name": "name", "type": "%s", "required": true}]
          }],
          "interfaceImplementations": [{
            "interface": "Facility",
            "className": "airport",
            "attributes": {"name": "id"}
          }]
        }
        """.formatted(type));
  }
}
