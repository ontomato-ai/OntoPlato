package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

import io.ontomato.dataengine.config.DataRagConfig;

/** The app pom's adapter modules are what the registry reports. */
class EnterpriseDataAdapterAssemblyTest {

	@Test
	void theEnterpriseEditionInstallsEveryAdapter() {
		try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext()) {
			ctx.register(DataRagConfig.class);
			ctx.scan("io.ontomato.dataengine.dataAdapter");
			ctx.refresh();
			List<DataAdapterProvider> installed = ctx.getBean(DataAdapterRegistry.class).installed();
			List<String> types = installed.stream().map(DataAdapterProvider::type).toList();
			assertTrue(types.containsAll(List.of("arangodb", "clickhouse", "db2", "dm", "duckdb", "elasticsearch",
					"gaussdb", "m3", "mongodb", "multi", "mysql", "neo4j", "opensearch", "oracle", "postgresql", "sqlserver")), types.toString());
		}
	}
}
