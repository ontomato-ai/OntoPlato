package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.JdbcDataMaterializationContract;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;

class SqlServerDataMaterializationContractTest {

	private static final String SERVER_URL = System.getenv("ONTOMATO_TEST_MSSQL_URL");
	private static final String USER = System.getenv().getOrDefault("ONTOMATO_TEST_MSSQL_USER", "sa");
	private static final String PASSWORD = System.getenv().getOrDefault("ONTOMATO_TEST_MSSQL_PASSWORD", "");

	private static String database;
	private static String url;

	@BeforeAll
	static void createDatabase() throws Exception {
		Assumptions.assumeTrue(SERVER_URL != null && !SERVER_URL.isBlank(),
				"ONTOMATO_TEST_MSSQL_URL is not set; skipping SQL Server materialization contract");
		database = "ontomato_jdbc_" + System.nanoTime();
		try (Connection connection = DriverManager.getConnection(SERVER_URL, USER, PASSWORD);
				Statement statement = connection.createStatement()) {
			statement.execute("CREATE DATABASE [" + database + "]");
		}
		url = withDatabase(SERVER_URL, database);
	}

	@AfterAll
	static void dropDatabase() throws Exception {
		if (database == null) {
			return;
		}
		try (Connection connection = DriverManager.getConnection(SERVER_URL, USER, PASSWORD);
				Statement statement = connection.createStatement()) {
			statement.execute("DROP DATABASE IF EXISTS [" + database + "]");
		}
	}

	@Test
	void sharedJdbcMaterializationAndIngestionContract() throws Exception {
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", url);
		connection.put("user", USER);
		connection.put("password", PASSWORD);
		String prefix = "jdm_" + System.nanoTime() + "_";
		JdbcDataMaterializationContract.verify(rule -> new SqlServerAdapter(connection, rule), prefix);
	}

	private static String withDatabase(String serverUrl, String name) {
		for (String marker : new String[] {";databaseName=", ";database="}) {
			int start = serverUrl.toLowerCase().indexOf(marker);
			if (start >= 0) {
				int end = serverUrl.indexOf(';', start + marker.length());
				return end < 0
						? serverUrl.substring(0, start) + marker + name
						: serverUrl.substring(0, start) + marker + name + serverUrl.substring(end);
			}
		}
		return serverUrl + ";databaseName=" + name;
	}
}
