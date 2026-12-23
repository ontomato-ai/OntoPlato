package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertFalse;

import org.junit.jupiter.api.Test;

class EsInterfaceCapabilityTest {

  @Test
  void keepsInterfaceReadsClosedWithoutIndexSideInterfaceFields() {
    assertFalse(new ElasticsearchAdapterProvider().supportsInterfaceReads());
    assertFalse(new OpensearchAdapterProvider().supportsInterfaceReads());
  }
}
