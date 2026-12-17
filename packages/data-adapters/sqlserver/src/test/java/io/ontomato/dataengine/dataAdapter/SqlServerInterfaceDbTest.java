package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.InterfaceReadContract;
import io.ontomato.dataengine.dataAdapter.test.SqlInterfaceCompileContract;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.Statement;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;

class SqlServerInterfaceDbTest {

  @Test
  void compilesInterfaceUnionsAndRelationships() throws Exception {
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.fixture("compile_");
    DataAdapterConnection connection = new DataAdapterConnection();
    SqlInterfaceCompileContract.verify(new SqlServerAdapter(connection, fixture.model()), fixture);
  }

  @Test
  void executesSourceLocalInterfaceUnionsAgainstRealSqlServer() throws Exception {
    String serverUrl = System.getenv("ONTOMATO_TEST_MSSQL_URL");
    Assumptions.assumeTrue(serverUrl != null && !serverUrl.isBlank(),
        "ONTOMATO_TEST_MSSQL_URL is required for the real SQL Server Interface test");
    String user = System.getenv().getOrDefault("ONTOMATO_TEST_MSSQL_USER", "sa");
    String password = System.getenv().getOrDefault("ONTOMATO_TEST_MSSQL_PASSWORD", "");
    String database = "ontomato_interface_" + System.nanoTime();
    String url = withDatabase(serverUrl, database);
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.fixture("iface_");

    try (Connection server = DriverManager.getConnection(serverUrl, user, password);
         Statement statement = server.createStatement()) {
      statement.execute("create database [" + database + "]");
    }
    try {
      try (Connection connection = DriverManager.getConnection(url, user, password);
           Statement statement = connection.createStatement()) {
        statement.execute("create table [" + fixture.airportClass()
            + "] ([id] varchar(64) primary key, [airport_name] varchar(200), [region] varchar(64), [alert_id] varchar(64))");
        statement.execute("create table [" + fixture.plantClass()
            + "] ([id] varchar(64) primary key, [plant_name] varchar(200), [region] varchar(64), [alert_id] varchar(64))");
        statement.execute("create table [" + fixture.alertClass()
            + "] ([id] varchar(64) primary key, [severity] varchar(64))");
        statement.execute("insert into [" + fixture.airportClass()
            + "] values ('a1','Alpha','east','al_high'),('a2','SecretAirport','west','al_low')");
        statement.execute("insert into [" + fixture.plantClass()
            + "] values ('p1','Gamma','west','al_high'),('p2','SecretPlant','east','al_low')");
        statement.execute("insert into [" + fixture.alertClass()
            + "] values ('al_high','high'),('al_low','low')");
      }
      DataAdapterConnection adapterConnection = new DataAdapterConnection();
      adapterConnection.put("url", url);
      adapterConnection.put("user", user);
      adapterConnection.put("password", password);
      InterfaceReadContract.verify(fixture,
          model -> new SqlServerAdapter(adapterConnection, model));
    } finally {
      try (Connection server = DriverManager.getConnection(serverUrl, user, password);
           Statement statement = server.createStatement()) {
        statement.execute("drop database if exists [" + database + "]");
      }
    }
  }

  private static String withDatabase(String serverUrl, String database) {
    for (String marker : new String[] { ";databaseName=", ";database=" }) {
      int start = serverUrl.toLowerCase().indexOf(marker);
      if (start < 0) continue;
      int end = serverUrl.indexOf(';', start + marker.length());
      return end < 0
          ? serverUrl.substring(0, start) + marker + database
          : serverUrl.substring(0, start) + marker + database + serverUrl.substring(end);
    }
    return serverUrl + ";databaseName=" + database;
  }
}
