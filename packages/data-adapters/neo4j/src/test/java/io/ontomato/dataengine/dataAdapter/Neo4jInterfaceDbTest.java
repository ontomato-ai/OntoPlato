package io.ontomato.dataengine.dataAdapter;

import io.ontomato.dataengine.dataAdapter.test.InterfaceReadContract;
import org.junit.jupiter.api.Assumptions;
import org.junit.jupiter.api.Test;
import org.neo4j.driver.AuthTokens;
import org.neo4j.driver.GraphDatabase;

class Neo4jInterfaceDbTest {

  @Test
  void executesSourceSideInterfaceUnionsAgainstRealNeo4j() throws Exception {
    String url = System.getenv("ONTOMATO_TEST_NEO4J_URL");
    Assumptions.assumeTrue(url != null && !url.isBlank(),
        "ONTOMATO_TEST_NEO4J_URL is required for the real Neo4j Interface test");
    String user = System.getenv().getOrDefault("ONTOMATO_TEST_NEO4J_USER", "neo4j");
    String password = System.getenv().getOrDefault("ONTOMATO_TEST_NEO4J_PASSWORD", "ontomato123");
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.graphFixture(
        "iface_" + System.nanoTime() + "_");

    try (var driver = GraphDatabase.driver(url, AuthTokens.basic(user, password));
         var session = driver.session()) {
      session.run("create (:`" + fixture.airportClass()
          + "` {id:'a1', airport_name:'Alpha', region:'east'})").consume();
      session.run("create (:`" + fixture.airportClass()
          + "` {id:'a2', airport_name:'SecretAirport', region:'west'})").consume();
      session.run("create (:`" + fixture.plantClass()
          + "` {id:'p1', plant_name:'Gamma', region:'west'})").consume();
      session.run("create (:`" + fixture.plantClass()
          + "` {id:'p2', plant_name:'SecretPlant', region:'east'})").consume();
      session.run("create (:`" + fixture.alertClass()
          + "` {id:'al_high', severity:'high'})").consume();
      session.run("create (:`" + fixture.alertClass()
          + "` {id:'al_low', severity:'low'})").consume();
      session.run("match (a:`" + fixture.airportClass() + "` {id:'a1'}), (x:`"
          + fixture.alertClass() + "` {id:'al_high'}) create (a)-[:`"
          + fixture.airportRelation() + "`]->(x)").consume();
      session.run("match (a:`" + fixture.airportClass() + "` {id:'a2'}), (x:`"
          + fixture.alertClass() + "` {id:'al_low'}) create (a)-[:`"
          + fixture.airportRelation() + "`]->(x)").consume();
      session.run("match (p:`" + fixture.plantClass() + "` {id:'p1'}), (x:`"
          + fixture.alertClass() + "` {id:'al_high'}) create (p)-[:`"
          + fixture.plantRelation() + "`]->(x)").consume();
      session.run("match (p:`" + fixture.plantClass() + "` {id:'p2'}), (x:`"
          + fixture.alertClass() + "` {id:'al_low'}) create (p)-[:`"
          + fixture.plantRelation() + "`]->(x)").consume();
      try {
        DataAdapterConnection connection = new DataAdapterConnection();
        connection.put("url", url);
        connection.put("user", user);
        connection.put("password", password);
        InterfaceReadContract.verify(fixture,
            model -> new Neo4jAdapter(connection, model));
      } finally {
        session.run("match (n) where n:`" + fixture.airportClass()
            + "` or n:`" + fixture.plantClass()
            + "` or n:`" + fixture.alertClass()
            + "` detach delete n").consume();
      }
    }
  }
}
