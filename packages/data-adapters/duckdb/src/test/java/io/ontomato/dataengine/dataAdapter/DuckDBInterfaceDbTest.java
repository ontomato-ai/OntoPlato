package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.InterfaceReadContract;
import io.ontomato.dataengine.dataAdapter.test.SqlInterfaceCompileContract;
import java.nio.file.Path;
import java.sql.DriverManager;
import java.sql.Statement;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class DuckDBInterfaceDbTest {

  @TempDir
  Path directory;

  @Test
  void compilesInterfaceUnionsAndRelationships() throws Exception {
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.fixture("compile_");
    DataAdapterConnection connection = new DataAdapterConnection();
    SqlInterfaceCompileContract.verify(new DuckDBAdapter(connection, fixture.model()), fixture);
  }

  @Test
  void executesSourceLocalInterfaceUnionsAgainstARealDatabase() throws Exception {
    String url = "jdbc:duckdb:" + directory.resolve("interface.duckdb");
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.fixture("iface_");
    try (var connection = DriverManager.getConnection(url); Statement statement = connection.createStatement()) {
      statement.execute("create table " + fixture.airportClass()
          + " (id varchar, airport_name varchar, region varchar, alert_id varchar)");
      statement.execute("create table " + fixture.plantClass()
          + " (id varchar, plant_name varchar, region varchar, alert_id varchar)");
      statement.execute("create table " + fixture.alertClass()
          + " (id varchar, severity varchar)");
      statement.execute("insert into " + fixture.airportClass()
          + " values ('a1','Alpha','east','al_high'),('a2','SecretAirport','west','al_low')");
      statement.execute("insert into " + fixture.plantClass()
          + " values ('p1','Gamma','west','al_high'),('p2','SecretPlant','east','al_low')");
      statement.execute("insert into " + fixture.alertClass()
          + " values ('al_high','high'),('al_low','low')");
    }
    DataAdapterConnection connection = new DataAdapterConnection();
    connection.put("url", url);
    InterfaceReadContract.verify(fixture,
        model -> new DuckDBAdapter(connection, model));
  }
}
