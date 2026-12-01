package io.ontomato.dataengine.service.impl;

import static org.junit.jupiter.api.Assertions.assertThrows;

import org.junit.jupiter.api.Test;

class OssIdentityTypesAbsentTest {

    @Test
    void ossIdentityTypesAreAbsentFromTheEnterpriseClasspath() {
        assertAbsent(
                "io.ontomato.dataengine.service.impl.AnonymousIdentityService",
                "io.ontomato.dataengine.service.impl.SingleDomainSvc",
                "io.ontomato.dataengine.service.impl.NoopSchemaPermissionService",
                "io.ontomato.dataengine.service.impl.OssSuperAdminSeed",
                "io.ontomato.dataengine.service.impl.AnonymousDataPermissionLookup",
                "io.ontomato.dataengine.service.impl.OssIdentityRuntimeSettings",
                "io.ontomato.dataengine.service.impl.EmptyExternalToolProvider");
    }

    private static void assertAbsent(String... names) {
        for (String name : names) {
            assertThrows(ClassNotFoundException.class, () -> Class.forName(name), name);
        }
    }
}
