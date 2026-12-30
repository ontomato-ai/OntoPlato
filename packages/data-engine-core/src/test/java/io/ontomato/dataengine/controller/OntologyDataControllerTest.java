package io.ontomato.dataengine.controller;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;

import io.ontomato.dataengine.dataAdapter.DataBatchResult;
import io.ontomato.dataengine.service.OntologyDataService;
import io.ontomato.dataengine.service.OntologyModelException;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import java.util.List;
import java.util.Map;
import org.junit.jupiter.api.Test;
import org.springframework.mock.web.MockHttpServletRequest;
import org.springframework.web.server.ResponseStatusException;

class OntologyDataControllerTest {

	private final OntologyDataService service = mock(OntologyDataService.class);
	private final OntologyDataController controller =
			new OntologyDataController(service, new WorkbenchServiceAuthentication("service-secret"));

	@Test
	void internalIngestionRequiresThePlatformServiceToken() {
		var request = new MockHttpServletRequest();

		ResponseStatusException refused = assertThrows(ResponseStatusException.class,
				() -> controller.upsertObjects(new OntologyDataController.ObjectBatchRequest(
						"d1", "Device", List.of(Map.of("id", "d1"))), request));

		assertEquals(403, refused.getStatusCode().value());
		verifyNoInteractions(service);
	}

	@Test
	void internalIngestionAcceptsTheServiceTokenAndPassesTheExplicitDomain() {
		var request = new MockHttpServletRequest();
		request.addHeader(WorkbenchServiceAuthentication.HEADER, "service-secret");
		var objects = List.<Map<String, Object>>of(Map.of("id", "d1"));
		when(service.upsertObjectsForService("d1", "Device", objects))
				.thenReturn(new DataBatchResult("postgresql", "upsert", 1, 1));

		var result = controller.upsertObjects(
				new OntologyDataController.ObjectBatchRequest("d1", "Device", objects), request);

		assertEquals(1, result.requested());
		verify(service).upsertObjectsForService("d1", "Device", objects);
	}

	@Test
	void internalIngestionRequiresAnExplicitDomain() {
		var request = new MockHttpServletRequest();
		request.addHeader(WorkbenchServiceAuthentication.HEADER, "service-secret");

		OntologyModelException refused = assertThrows(OntologyModelException.class,
				() -> controller.upsertObjects(new OntologyDataController.ObjectBatchRequest(
						" ", "Device", List.of(Map.of("id", "d1"))), request));

		assertEquals(422, refused.status());
		assertEquals("INVALID_DATA_OPERATION", refused.code());
		verifyNoInteractions(service);
	}
}
