package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.JdbcDataMaterializationContract;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.testcontainers.containers.MySQLContainer;

class MysqlDataMaterializationContractTest {

	private static final String EXTERNAL_URL = System.getenv("ONTOMATO_TEST_MYSQL_URL");
	private static final String EXTERNAL_USER = System.getenv("ONTOMATO_TEST_MYSQL_USER");
	private static final String EXTERNAL_PASSWORD = System.getenv("ONTOMATO_TEST_MYSQL_PASSWORD");

	private static MySQLContainer<?> container;
	private static String url;
	private static String user;
	private static String password;
	private static String externalDatabase;

	@BeforeAll
	static void startDatabase() throws Exception {
		if (EXTERNAL_URL != null) {
			// The shared MySQL contract expects a server URL and creates throwaway databases itself.
			user = EXTERNAL_USER == null ? "root" : EXTERNAL_USER;
			password = EXTERNAL_PASSWORD == null ? "" : EXTERNAL_PASSWORD;
			String database = "ontomato_jdbc_" + System.nanoTime();
			try (var connection = java.sql.DriverManager.getConnection(EXTERNAL_URL, user, password);
					var statement = connection.createStatement()) {
				statement.execute("CREATE DATABASE `" + database + "` CHARACTER SET utf8mb4");
			}
			externalDatabase = database;
			url = withDatabase(EXTERNAL_URL, database);
			return;
		}
		org.junit.jupiter.api.Assumptions.assumeTrue(dockerAvailable(),
				"Docker is not running and ONTOMATO_TEST_MYSQL_URL is not set");
		container = new MySQLContainer<>("mysql:8.4").withDatabaseName("ontomato_data_ingestion");
		container.start();
		url = container.getJdbcUrl();
		user = container.getUsername();
		password = container.getPassword();
	}

	@AfterAll
	static void stopDatabase() {
		if (container != null) {
			container.stop();
		}
		if (externalDatabase != null) {
			try (var connection = java.sql.DriverManager.getConnection(EXTERNAL_URL, user, password);
					var statement = connection.createStatement()) {
				statement.execute("DROP DATABASE IF EXISTS `" + externalDatabase + "`");
			} catch (Exception ignored) {
				// Best-effort cleanup of the throwaway external database.
			}
		}
	}

	@Test
	void sharedJdbcMaterializationAndIngestionContract() throws Exception {
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", url);
		connection.put("user", user);
		connection.put("password", password);
		String prefix = "jdm_" + System.nanoTime() + "_";
		JdbcDataMaterializationContract.verify(rule -> new MysqlAdapter(connection, rule), prefix);
	}

	private static String withDatabase(String serverUrl, String database) {
		int query = serverUrl.indexOf('?');
		return query >= 0
				? serverUrl.substring(0, query).replaceAll("/[^/?]*$", "/" + database) + serverUrl.substring(query)
				: serverUrl.replaceAll("/[^/]*$", "/" + database);
	}

	private static boolean dockerAvailable() {
		try {
			return org.testcontainers.DockerClientFactory.instance().isDockerAvailable();
		} catch (Throwable ignored) {
			return false;
		}
	}
}
