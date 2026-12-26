package io.ontomato.dataengine.service.agent;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import org.junit.jupiter.api.Test;

class PythonHelperDocsTest {
  @Test
  void rendersThePraxisInputAndResultContract() {
    String docs = PythonHelperDocs.markdown();

    assertTrue(docs.contains("target_class=None, target_id=None"));
    assertTrue(docs.contains("praxis_subjects(role=None)"));
    assertTrue(docs.contains("RunSummary objects with id, templateRef, status"));
    assertTrue(docs.contains("CandidateReport with roleCode, candidates, degraded and fallback"));
    assertTrue(docs.contains("knowledge_bind_attribute(class_name, object_id, attribute_name, document_id, space_id)"));
    assertTrue(docs.contains("knowledge_append_attribute(class_name, object_id, attribute_name, section_title, content, idempotency_key, wait=False)"));
    assertFalse(docs.contains("_praxis_call"));
  }
}
