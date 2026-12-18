package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;

import org.junit.jupiter.api.Test;

class TDengineAdapterProviderTest {

	private final TDengineAdapterProvider provider = new TDengineAdapterProvider();

	@Test
	void metadata() {
		assertEquals("tdengine", provider.type());
		assertEquals("TDengine", provider.label());
		assertTrue(provider.requiresJoinFields());
		assertTrue(provider.supportsInterfaceReads());
		assertEquals(List.of("url", "user", "password"), provider.connectionFields());
		assertEquals("jdbc:TAOS-WS://host:6041/db", provider.connectionExamples().get("url"));
		assertEquals("root", provider.connectionExamples().get("user"));
	}
}
