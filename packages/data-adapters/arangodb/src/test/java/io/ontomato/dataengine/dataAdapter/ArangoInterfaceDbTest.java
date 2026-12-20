package io.ontomato.dataengine.dataAdapter;

import com.arangodb.ArangoDB;
import com.arangodb.ArangoDatabase;
import com.arangodb.entity.CollectionType;
import com.arangodb.model.CollectionCreateOptions;
import io.ontomato.dataengine.dataAdapter.test.InterfaceReadContract;
import java.util.Map;
import org.junit.jupiter.api.Test;

class ArangoInterfaceDbTest {

  @Test
  void executesSourceSideInterfaceUnionsAgainstRealArangoDb() throws Exception {
    String url = System.getenv().getOrDefault(
        "ONTOMATO_TEST_ARANGO_URL", "http://127.0.0.1:18529");
    String user = System.getenv().getOrDefault("ONTOMATO_TEST_ARANGO_USER", "root");
    String password = System.getenv().getOrDefault("ONTOMATO_TEST_ARANGO_PASSWORD", "ontomato");
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.graphFixture(
        "iface_" + System.nanoTime() + "_");
    ArangoDB client = client(url, user, password);
    try {
      ArangoDatabase database = client.db(ArangoAdapter.databaseName(url));
      database.createCollection(fixture.airportClass());
      database.createCollection(fixture.plantClass());
      database.createCollection(fixture.alertClass());
      database.createCollection(fixture.airportRelation(),
          new CollectionCreateOptions().type(CollectionType.EDGES));
      database.createCollection(fixture.plantRelation(),
          new CollectionCreateOptions().type(CollectionType.EDGES));
      database.collection(fixture.airportClass()).insertDocument(
          Map.of("_key", "a1", "id", "a1", "airport_name", "Alpha", "region", "east"));
      database.collection(fixture.airportClass()).insertDocument(
          Map.of("_key", "a2", "id", "a2", "airport_name", "SecretAirport", "region", "west"));
      database.collection(fixture.plantClass()).insertDocument(
          Map.of("_key", "p1", "id", "p1", "plant_name", "Gamma", "region", "west"));
      database.collection(fixture.plantClass()).insertDocument(
          Map.of("_key", "p2", "id", "p2", "plant_name", "SecretPlant", "region", "east"));
      database.collection(fixture.alertClass()).insertDocument(
          Map.of("_key", "al_high", "id", "al_high", "severity", "high"));
      database.collection(fixture.alertClass()).insertDocument(
          Map.of("_key", "al_low", "id", "al_low", "severity", "low"));
      database.collection(fixture.airportRelation()).insertDocument(Map.of(
          "_from", fixture.airportClass() + "/a1",
          "_to", fixture.alertClass() + "/al_high"));
      database.collection(fixture.airportRelation()).insertDocument(Map.of(
          "_from", fixture.airportClass() + "/a2",
          "_to", fixture.alertClass() + "/al_low"));
      database.collection(fixture.plantRelation()).insertDocument(Map.of(
          "_from", fixture.plantClass() + "/p1",
          "_to", fixture.alertClass() + "/al_high"));
      database.collection(fixture.plantRelation()).insertDocument(Map.of(
          "_from", fixture.plantClass() + "/p2",
          "_to", fixture.alertClass() + "/al_low"));
      try {
        DataAdapterConnection connection = new DataAdapterConnection();
        connection.putString("url", url);
        connection.putString("user", user);
        connection.putString("password", password);
        InterfaceReadContract.verify(fixture,
            model -> new ArangoAdapter(connection, model));
      } finally {
        database.collection(fixture.plantRelation()).drop();
        database.collection(fixture.airportRelation()).drop();
        database.collection(fixture.plantClass()).drop();
        database.collection(fixture.airportClass()).drop();
        database.collection(fixture.alertClass()).drop();
      }
    } finally {
      client.shutdown();
    }
  }

  private static ArangoDB client(String url, String user, String password) {
    String base = ArangoAdapter.httpBaseUrl(url);
    String authority = base.substring(base.indexOf("://") + 3);
    int colon = authority.lastIndexOf(':');
    String host = colon < 0 ? authority : authority.substring(0, colon);
    int port = colon < 0 ? 8529 : Integer.parseInt(authority.substring(colon + 1));
    return new ArangoDB.Builder().host(host, port).user(user).password(password).build();
  }
}
