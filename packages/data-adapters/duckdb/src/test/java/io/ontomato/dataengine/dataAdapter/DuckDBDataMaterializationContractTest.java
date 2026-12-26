package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.JdbcDataMaterializationContract;
import java.nio.file.Path;
import java.sql.DriverManager;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class DuckDBDataMaterializationContractTest {

	@TempDir
	Path directory;

	@Test
	void sharedJdbcMaterializationAndIngestionContract() throws Exception {
		String url = "jdbc:duckdb:" + directory.resolve("materialization.duckdb");
		try (var ignored = DriverManager.getConnection(url)) {
			// File-backed DuckDB so every adapter call sees the same database.
		}
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", url);
		String prefix = "jdm_" + System.nanoTime() + "_";
		JdbcDataMaterializationContract.verify(rule -> new DuckDBAdapter(connection, rule), prefix);
	}
}
