package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.JdbcDataMaterializationContract;
import org.junit.jupiter.api.AfterAll;
import org.junit.jupiter.api.BeforeAll;
import org.junit.jupiter.api.Test;
import org.testcontainers.containers.PostgreSQLContainer;

class PostgreDataMaterializationContractTest {

	private static final String EXTERNAL_URL = System.getenv("ONTOMATO_TEST_PG_URL");
	private static final String EXTERNAL_USER = System.getenv("ONTOMATO_TEST_PG_USER");
	private static final String EXTERNAL_PASSWORD = System.getenv("ONTOMATO_TEST_PG_PASSWORD");

	private static PostgreSQLContainer<?> container;
	private static String url;
	private static String user;
	private static String password;

	@BeforeAll
	static void startDatabase() {
		if (EXTERNAL_URL != null) {
			url = EXTERNAL_URL;
			user = EXTERNAL_USER == null ? "postgres" : EXTERNAL_USER;
			password = EXTERNAL_PASSWORD == null ? "" : EXTERNAL_PASSWORD;
			return;
		}
		org.junit.jupiter.api.Assumptions.assumeTrue(dockerAvailable(),
				"Docker is not running and ONTOMATO_TEST_PG_URL is not set");
		container = new PostgreSQLContainer<>("postgres:16-alpine");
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
	}

	@Test
	void sharedJdbcMaterializationAndIngestionContract() throws Exception {
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", url);
		connection.put("user", user);
		connection.put("password", password);
		String prefix = "jdm_" + System.nanoTime() + "_";
		JdbcDataMaterializationContract.verify(rule -> new PostgreAdapter(connection, rule), prefix);
	}

	private static boolean dockerAvailable() {
		try {
			return org.testcontainers.DockerClientFactory.instance().isDockerAvailable();
		} catch (Throwable ignored) {
			return false;
		}
	}
}
