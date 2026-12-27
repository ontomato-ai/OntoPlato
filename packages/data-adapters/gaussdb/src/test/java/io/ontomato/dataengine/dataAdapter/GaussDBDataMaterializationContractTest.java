package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.JdbcDataMaterializationContract;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;

class GaussDBDataMaterializationContractTest {

	private static final String URL = System.getenv("ONTOMATO_TEST_GAUSSDB_URL");
	private static final String USER = System.getenv("ONTOMATO_TEST_GAUSSDB_USER");
	private static final String PASSWORD = System.getenv("ONTOMATO_TEST_GAUSSDB_PASSWORD");

	@Test
	void sharedJdbcMaterializationAndIngestionContract() throws Exception {
		Assumptions.assumeTrue(URL != null && !URL.isBlank(),
				"ONTOMATO_TEST_GAUSSDB_URL is not set; skipping GaussDB materialization contract");
		DataAdapterConnection connection = new DataAdapterConnection();
		connection.put("url", URL);
		connection.put("user", USER == null ? "gaussdb" : USER);
		connection.put("password", PASSWORD == null ? "" : PASSWORD);
		String prefix = "jdm_" + System.nanoTime() + "_";
		JdbcDataMaterializationContract.verify(rule -> new GaussDBAdapter(connection, rule), prefix);
	}
}
