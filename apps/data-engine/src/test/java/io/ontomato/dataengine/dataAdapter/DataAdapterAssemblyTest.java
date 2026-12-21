package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.util.List;

import org.junit.jupiter.api.Test;
import org.springframework.context.annotation.AnnotationConfigApplicationContext;

import io.ontomato.dataengine.config.DataRagConfig;
import io.ontomato.dataengine.core.db.jdbc.JdbcProps;

/** Built-in adapters are discovered via Java SPI; proprietary adapters are loaded only when installed as plugins. */
class DataAdapterAssemblyTest {

	@Test
	void installsBuiltInAdaptersWithoutProprietaryPlugins() {
		try (AnnotationConfigApplicationContext ctx = new AnnotationConfigApplicationContext()) {
			ctx.register(DataRagConfig.class, JdbcProps.class);
			ctx.scan("io.ontomato.dataengine.dataAdapter");
			ctx.refresh();
			List<DataAdapterProvider> installed = ctx.getBean(DataAdapterRegistry.class).installed();
			List<String> types = installed.stream().map(DataAdapterProvider::type).toList();
			assertTrue(types.containsAll(List.of("arangodb", "clickhouse", "duckdb", "elasticsearch",
					"gaussdb", "m3", "mongodb", "multi", "mysql", "neo4j", "opensearch", "postgresql", "sqlserver",
					"tdengine")), types.toString());
			assertFalse(types.contains("dm"), types.toString());
			assertFalse(types.contains("db2"), types.toString());
			assertFalse(types.contains("oracle"), types.toString());
		}
	}
}
