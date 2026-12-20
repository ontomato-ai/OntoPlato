package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertFalse;

import org.junit.jupiter.api.Test;

class M3InterfaceCapabilityTest {

  @Test
  void keepsInterfaceReadsClosedWhileM3ParsesDslExternally() {
    assertFalse(new M3AdapterProvider().supportsInterfaceReads());
  }
}
