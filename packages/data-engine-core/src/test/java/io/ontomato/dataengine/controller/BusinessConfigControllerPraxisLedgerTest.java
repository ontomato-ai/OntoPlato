package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.PraxisLedgerConnectionService;
import io.ontomato.dataengine.service.authorization.ManagementRequestAccess;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

class BusinessConfigControllerPraxisLedgerTest {

  @Test
  void returnsTheBuiltInLedgerResolvedForTheAuthenticatedDomain() {
    User user = mock(User.class);
    when(user.getDomainId()).thenReturn("d1");
    ManagementRequestAccess management = mock(ManagementRequestAccess.class);
    when(management.require(anyString())).thenReturn(user);
    PraxisLedgerConnectionService connections = mock(PraxisLedgerConnectionService.class);
    JSONObject ledger = new JSONObject()
        .fluentPut("id", "ledger")
        .fluentPut("adapterType", "postgresql")
        .fluentPut("readOnly", true);
    when(connections.connection("d1")).thenReturn(ledger);

    BusinessConfigController controller = new BusinessConfigController();
    ReflectionTestUtils.setField(controller, "management", management);
    ReflectionTestUtils.setField(controller, "praxisLedgerConnectionService", connections);

    JSONObject result = controller.praxisLedgerConnection();

    assertTrue(result.getBooleanValue("success"), result.toJSONString());
    assertEquals(ledger, result.getJSONObject("data").getJSONObject("ledger"));
    verify(management).require("settings.connections.change");
  }
}
