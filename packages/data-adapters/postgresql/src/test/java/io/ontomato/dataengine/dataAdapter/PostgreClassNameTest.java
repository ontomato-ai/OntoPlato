package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.Map;
import java.util.Optional;

import org.junit.jupiter.api.Test;

/** A PostgreSQL class is a table: its name keeps the default identifier rule, and an M3-style path is refused. */
class PostgreClassNameTest {

	private final PostgreAdapter adapter = new PostgreAdapter(new DataAdapterConnection(), Map.of());

	@Test
	void anIdentifierIsAccepted() {
		assertEquals(Optional.empty(), adapter.rejectClassName("Pump"));
		assertEquals(Optional.empty(), adapter.rejectClassName("_pump_2"));
	}

	@Test
	void anythingElseIsRefusedWithTheIdentifierRule() {
		var expected = Optional.of(ClassNameRejection.IDENTIFIER);
		assertEquals(expected, adapter.rejectClassName("/x/y"));
		assertEquals(expected, adapter.rejectClassName("2pump"));
		assertEquals(expected, adapter.rejectClassName("pump-2"));
		assertEquals(expected, adapter.rejectClassName("my pump"));
	}
}
