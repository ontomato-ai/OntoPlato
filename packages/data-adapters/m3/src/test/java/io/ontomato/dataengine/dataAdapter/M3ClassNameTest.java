package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.List;
import java.util.Map;
import java.util.Optional;

import org.junit.jupiter.api.Test;

/** M3 names a class /namespace/name, in a namespace the domain's model already uses; that is M3's rule alone. */
class M3ClassNameTest {

	private static Optional<ClassNameRejection> reject(List<String> existing, String className) {
		List<Map<String, Object>> classDefs = existing.stream().map(name -> Map.<String, Object>of("className", name)).toList();
		return new M3Adapter(new DataAdapterConnection(), classDefs).rejectClassName(className);
	}

	@Test
	void aPathInTheNamespaceOfTheExistingClassesIsAccepted() {
		assertEquals(Optional.empty(), reject(List.of("/rc11/employee", "/rc11/dept"), "/rc11/kb_after"));
		assertEquals(Optional.empty(), reject(List.of("/rc11/employee"), "/rc11/设备"));
	}

	@Test
	void aNameOutsideTheExistingNamespaceIsRefusedNamingThatNamespace() {
		var expected = Optional.of(new ClassNameRejection("Admin.class.m3NamespaceError", List.of("rc11")));
		assertEquals(expected, reject(List.of("/rc11/employee"), "/other/kb_after"));
		assertEquals(expected, reject(List.of("/rc11/employee"), "rc11_kb_after"));
		assertEquals(expected, reject(List.of("/rc11/employee"), "/rc11"));
		assertEquals(expected, reject(List.of("/rc11/employee"), "/rc11/kb/after"));
		assertEquals(expected, reject(List.of("/rc11/employee"), "/rc11/kb after"));
	}

	@Test
	void aModelWithoutClassesAcceptsAnyWellFormedPathAndRefusesTheRest() {
		assertEquals(Optional.empty(), reject(List.of(), "/plant/Pump"));
		var expected = Optional.of(new ClassNameRejection("Admin.class.m3PathError", List.of()));
		assertEquals(expected, reject(List.of(), "Pump"));
		assertEquals(expected, reject(List.of(), "/plant/"));
		assertEquals(expected, reject(List.of(), "//Pump"));
	}
}
