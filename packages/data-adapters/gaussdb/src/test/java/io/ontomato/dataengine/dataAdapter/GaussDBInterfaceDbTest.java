package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.InterfaceReadContract;
import io.ontomato.dataengine.dataAdapter.test.SqlInterfaceCompileContract;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;

class GaussDBInterfaceDbTest {

  @Test
  void compilesInterfaceUnionsAndRelationships() throws Exception {
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.fixture("compile_");
    DataAdapterConnection connection = new DataAdapterConnection();
    SqlInterfaceCompileContract.verify(new GaussDBAdapter(connection, fixture.model()), fixture);
  }

  @Test
  void executesSourceLocalInterfaceUnionsAgainstRealOpenGauss() throws Exception {
    String url = System.getenv("ONTOMATO_TEST_GAUSSDB_URL");
    Assumptions.assumeTrue(url != null && !url.isBlank(),
        "ONTOMATO_TEST_GAUSSDB_URL is required for the real GaussDB/OpenGauss Interface test");
    String user = System.getenv().getOrDefault("ONTOMATO_TEST_GAUSSDB_USER", "gaussdb");
    String password = System.getenv().getOrDefault("ONTOMATO_TEST_GAUSSDB_PASSWORD", "");
    String prefix = "iface_" + System.nanoTime() + "_";
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.fixture(prefix);

    try (Connection connection = DriverManager.getConnection(url, user, password);
         Statement statement = connection.createStatement()) {
      statement.execute("create table " + fixture.airportClass()
          + " (id varchar(64) primary key, airport_name varchar(200), region varchar(64), alert_id varchar(64))");
      statement.execute("create table " + fixture.plantClass()
          + " (id varchar(64) primary key, plant_name varchar(200), region varchar(64), alert_id varchar(64))");
      statement.execute("create table " + fixture.alertClass()
          + " (id varchar(64) primary key, severity varchar(64))");
      statement.execute("insert into " + fixture.airportClass()
          + " values ('a1','Alpha','east','al_high'),('a2','SecretAirport','west','al_low')");
      statement.execute("insert into " + fixture.plantClass()
          + " values ('p1','Gamma','west','al_high'),('p2','SecretPlant','east','al_low')");
      statement.execute("insert into " + fixture.alertClass()
          + " values ('al_high','high'),('al_low','low')");
    }
    try {
      DataAdapterConnection adapterConnection = new DataAdapterConnection();
      adapterConnection.put("url", url);
      adapterConnection.put("user", user);
      adapterConnection.put("password", password);
      InterfaceReadContract.verify(fixture,
          model -> new GaussDBAdapter(adapterConnection, model));
    } finally {
      try (Connection connection = DriverManager.getConnection(url, user, password);
           Statement statement = connection.createStatement()) {
        statement.execute("drop table if exists " + fixture.plantClass());
        statement.execute("drop table if exists " + fixture.airportClass());
        statement.execute("drop table if exists " + fixture.alertClass());
      }
    }
  }
}
