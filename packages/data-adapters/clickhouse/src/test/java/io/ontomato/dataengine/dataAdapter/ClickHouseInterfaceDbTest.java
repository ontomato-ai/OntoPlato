package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.InterfaceReadContract;
import io.ontomato.dataengine.dataAdapter.test.SqlInterfaceCompileContract;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import org.junit.jupiter.api.Test;

class ClickHouseInterfaceDbTest {

  @Test
  void compilesInterfaceUnionsAndRelationships() throws Exception {
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.fixture("compile_");
    DataAdapterConnection connection = new DataAdapterConnection();
    SqlInterfaceCompileContract.verify(new ClickHouseAdapter(connection, fixture.model()), fixture);
  }

  @Test
  void executesSourceLocalInterfaceUnionsAgainstRealClickHouse() throws Exception {
    String url = System.getenv().getOrDefault(
        "ONTOMATO_TEST_CLICKHOUSE_URL", "jdbc:clickhouse://127.0.0.1:18123/default");
    String user = System.getenv().getOrDefault("ONTOMATO_TEST_CLICKHOUSE_USER", "ontomato");
    String password = System.getenv().getOrDefault("ONTOMATO_TEST_CLICKHOUSE_PASSWORD", "ontomato");
    String prefix = "iface_" + System.nanoTime() + "_";
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.fixture(prefix);

    try (Connection connection = DriverManager.getConnection(url, user, password);
         Statement statement = connection.createStatement()) {
      statement.execute("create table `" + fixture.airportClass()
          + "` (id String, airport_name String, region String, alert_id String) engine = MergeTree order by id");
      statement.execute("create table `" + fixture.plantClass()
          + "` (id String, plant_name String, region String, alert_id String) engine = MergeTree order by id");
      statement.execute("create table `" + fixture.alertClass()
          + "` (id String, severity String) engine = MergeTree order by id");
      statement.execute("insert into `" + fixture.airportClass()
          + "` values ('a1','Alpha','east','al_high'),('a2','SecretAirport','west','al_low')");
      statement.execute("insert into `" + fixture.plantClass()
          + "` values ('p1','Gamma','west','al_high'),('p2','SecretPlant','east','al_low')");
      statement.execute("insert into `" + fixture.alertClass()
          + "` values ('al_high','high'),('al_low','low')");
    }
    try {
      DataAdapterConnection adapterConnection = new DataAdapterConnection();
      adapterConnection.putString("url", url);
      adapterConnection.putString("user", user);
      adapterConnection.putString("password", password);
      InterfaceReadContract.verify(fixture,
          model -> new ClickHouseAdapter(adapterConnection, model));
    } finally {
      try (Connection connection = DriverManager.getConnection(url, user, password);
           Statement statement = connection.createStatement()) {
        statement.execute("drop table if exists `" + fixture.plantClass() + "`");
        statement.execute("drop table if exists `" + fixture.airportClass() + "`");
        statement.execute("drop table if exists `" + fixture.alertClass() + "`");
      }
    }
  }
}
