package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;

import java.util.Map;

import org.junit.jupiter.api.Test;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;

class TDengineAdapterUnsupportedOperationTest {

	private final TDengineAdapter adapter = new TDengineAdapter(null, null);

	@Test
	void sandboxPermissionIsUnsupportedWithoutOpeningAConnection() {
		assertFalse(adapter.supportsWriteActions());
		assertFalse(adapter.supportsSandbox());
		assertEquals("unsupported", adapter.probeSandboxPermission("dep001").status());
	}

	@Test
	void writeOperationsThrowExplicitUnsupportedErrors() {
		assertUnsupported(() -> adapter.createNamespace("ns"), "createNamespace");
		assertUnsupported(() -> adapter.truncateNamespace("ns"), "truncateNamespace");
		assertUnsupported(() -> adapter.dropNamespace("ns"), "dropNamespace");
		assertUnsupported(() -> adapter.createClass("ns", Map.of()), "createClass");
		assertUnsupported(() -> adapter.createEdgeType("ns", "edge"), "createEdgeType");
		assertUnsupported(() -> adapter.insertObjects("ns", Map.of(), new JSONArray()), "insertObjects");
		assertUnsupported(() -> adapter.updateObjects("ns", Map.of(), new JSONObject(), new JSONObject()),
				"updateObjects");
		assertUnsupported(() -> adapter.deleteObjects("ns", Map.of(), new JSONObject()), "deleteObjects");
		assertUnsupported(() -> adapter.createEdge("ns", "rel", "c1", "o1", "c2", "o2"), "createEdge");
		assertUnsupported(() -> adapter.deleteEdge("ns", "rel", "c1", "o1", "c2", "o2"), "deleteEdge");
		assertUnsupported(() -> adapter.query(new JSONObject(), "s", "d", null, null), "query");
	}

	private void assertUnsupported(org.junit.jupiter.api.function.Executable executable, String operation) {
		assertThrows(UnsupportedDataAdapterOperationException.class, executable, operation);
	}
}
