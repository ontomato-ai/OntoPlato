package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.sys.impl.DomainDataTable.SYS_PERMISSION_ATTR_SOURCE;
import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Locale;

import org.junit.jupiter.api.Test;

import com.fasterxml.jackson.databind.json.JsonMapper;
import com.fasterxml.jackson.databind.node.ObjectNode;

/** A 5.0 (format 3) package still imports after derived user attribute definitions joined the package. */
class DomainConfigPackageVersionTest {

    private static final JsonMapper JSON = new JsonMapper();

    private static ObjectNode tables(boolean withSources) {
        ObjectNode tables = JSON.createObjectNode();
        for (DomainDataTable table : DomainDataTable.CONFIG_PACKAGE_TABLES)
            if (withSources || table != SYS_PERMISSION_ATTR_SOURCE) tables.putArray(table.key());
        return tables;
    }

    private static ObjectNode bundle(int version, boolean withSources) {
        ObjectNode bundle = JSON.createObjectNode().put("format", DomainConfigPackage.FORMAT)
                .put("formatVersion", version).put("kind", "backup").put("sourceProductVersion", "5.0.0");
        bundle.putObject("domain").put("id", "d");
        bundle.putArray("users").addObject().put("id", "admin").put("loginCode", "admin").put("isAdmin", 1);
        bundle.set("tables", tables(withSources));
        return bundle;
    }

    @Test
    void aFormatThreePackageImportsWithNoDerivedAttributeDefinitions() {
        var parsed = DomainConfigPackage.parse(bundle(3, false), tables(true), "d", Locale.ENGLISH);

        assertEquals(DomainDataTable.CONFIG_PACKAGE_TABLES.size(), parsed.tables().size());
        assertEquals(List.of(), parsed.tables().get(SYS_PERMISSION_ATTR_SOURCE));
    }

    @Test
    void eachFormatCarriesExactlyItsOwnTables() {
        assertDoesNotThrow(() -> DomainConfigPackage.parse(bundle(4, true), tables(true), "d", Locale.ENGLISH));
        assertThrows(RuntimeException.class,
                () -> DomainConfigPackage.parse(bundle(4, false), tables(true), "d", Locale.ENGLISH));
        assertThrows(RuntimeException.class,
                () -> DomainConfigPackage.parse(bundle(3, true), tables(true), "d", Locale.ENGLISH));
        // The expected target snapshot is always read from this version.
        assertThrows(RuntimeException.class,
                () -> DomainConfigPackage.parse(bundle(3, false), tables(false), "d", Locale.ENGLISH));
    }

    @Test
    void legacyManagementPolicyOperationPackagesParseAndBuildConversionImpact() {
        ObjectNode legacy = bundle(4, true);
        ObjectNode legacyTables = (ObjectNode) legacy.path("tables");
        legacyTables.remove("management_policy_group");
        var legacyOps = legacyTables.putArray("management_policy_operation");
        legacyTables.withArray("sys_post").addObject()
                .put("id", "p-mgmt").put("domain_id", "d").put("post_name", "Ops Policy").put("post_type", 1);
        legacyTables.withArray("sys_role").addObject()
                .put("id", "r-ops").put("domain_id", "d").put("role_name", "Ops").put("role_type", 0);
        legacyTables.withArray("sys_role_post_rlt").addObject()
                .put("id", "rp-1").put("role_id", "r-ops").put("post_id", "p-mgmt").put("post_type", 1);
        legacyTables.withArray("sys_role_user_rlt").addObject()
                .put("id", "ru-1").put("role_id", "r-ops").put("user_id", "admin");
        legacyOps.addObject().put("domain_id", "d").put("policy_id", "p-mgmt").put("operation_id", "skills.library.change");
        legacyOps.addObject().put("domain_id", "d").put("policy_id", "p-mgmt").put("operation_id", "records.audit.read");

        var parsed = DomainConfigPackage.parse(legacy, tables(true), "d", Locale.SIMPLIFIED_CHINESE);
        assertEquals(2, parsed.legacyManagementOperations().size());
        assertTrue(parsed.tables().get(DomainDataTable.MANAGEMENT_POLICY_GROUP).isEmpty());

        var ops = new io.ontomato.dataengine.service.authorization.ManagementOperations(List.of(() -> List.of(
                new io.ontomato.dataengine.service.authorization.ManagementOperations.Operation(
                        "skills.library.read", "Read skills",
                        io.ontomato.dataengine.service.authorization.ManagementOperations.Access.READ),
                new io.ontomato.dataengine.service.authorization.ManagementOperations.Operation(
                        "skills.library.change", "Change skills",
                        io.ontomato.dataengine.service.authorization.ManagementOperations.Access.CHANGE),
                new io.ontomato.dataengine.service.authorization.ManagementOperations.Operation(
                        "records.audit.read", "Read audit",
                        io.ontomato.dataengine.service.authorization.ManagementOperations.Access.READ),
                new io.ontomato.dataengine.service.authorization.ManagementOperations.Operation(
                        "records.monitoring.read", "Read monitoring",
                        io.ontomato.dataengine.service.authorization.ManagementOperations.Access.READ))));
        var conversion = ops.convertLegacyOperations(List.of("skills.library.change", "records.audit.read"));
        assertEquals(java.util.Map.of("skills", io.ontomato.dataengine.service.authorization.ManagementOperations.Access.CHANGE),
                conversion.grants());

        var implied = new java.util.ArrayList<DomainConfigImportService.ImportedChangeImpliesRead>();
        var reconfig = new java.util.ArrayList<DomainConfigImportService.ImportedReconfigurationRequired>();
        DomainConfigImportService.buildLegacyManagementImpact(
                parsed,
                java.util.Map.of("p-mgmt", conversion),
                java.util.Map.of(DomainDataTable.SYS_POST, java.util.Map.of("p-mgmt", "p-mgmt")),
                Locale.SIMPLIFIED_CHINESE,
                implied,
                reconfig);

        assertEquals(1, implied.size());
        assertEquals("skills", implied.getFirst().groupId());
        assertEquals(List.of("skills.library.read"), implied.getFirst().addedReadOperations());
        assertEquals(List.of("r-ops"), implied.getFirst().affectedRoleIds());
        assertEquals(1, implied.getFirst().affectedUserCount());

        assertEquals(1, reconfig.size());
        assertEquals("records", reconfig.getFirst().groupId());
        assertEquals(List.of("records.audit.read"), reconfig.getFirst().originalOperations());
        assertEquals(List.of("r-ops"), reconfig.getFirst().affectedRoleIds());
        assertEquals(1, reconfig.getFirst().affectedUserCount());
        assertEquals("需要管理员重新配置", reconfig.getFirst().note());

        // Packages carrying both legacy and new management tables are rejected.
        legacyTables.putArray("management_policy_group");
        assertThrows(DomainConfigPackage.Refusal.class,
                () -> DomainConfigPackage.parse(legacy, tables(true), "d", Locale.ENGLISH));
    }
}
