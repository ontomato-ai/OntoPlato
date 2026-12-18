package io.ontomato.dataengine.dataAdapter;

import com.mongodb.ConnectionString;
import com.mongodb.client.MongoClient;
import com.mongodb.client.MongoClients;
import com.mongodb.client.MongoDatabase;
import io.ontomato.dataengine.dataAdapter.test.InterfaceReadContract;
import java.util.List;
import org.bson.Document;
import org.junit.jupiter.api.Test;

class MongoInterfaceDbTest {

  @Test
  void executesSourceSideInterfaceUnionsAgainstRealMongodb() throws Exception {
    String url = System.getenv().getOrDefault(
        "ONTOMATO_TEST_MONGODB_URL", "mongodb://127.0.0.1:27019");
    String databaseName = new ConnectionString(url).getDatabase();
    if (databaseName == null || databaseName.isBlank()) databaseName = "test";
    InterfaceReadContract.Fixture fixture = InterfaceReadContract.fixture("iface_");

    try (MongoClient client = MongoClients.create(url)) {
      MongoDatabase database = client.getDatabase(databaseName);
      database.getCollection(fixture.airportClass()).insertMany(List.of(
          Document.parse("{_id:'a1',id:'a1',airport_name:'Alpha',region:'east',alert_id:'al_high'}"),
          Document.parse("{_id:'a2',id:'a2',airport_name:'SecretAirport',region:'west',alert_id:'al_low'}")));
      database.getCollection(fixture.plantClass()).insertMany(List.of(
          Document.parse("{_id:'p1',id:'p1',plant_name:'Gamma',region:'west',alert_id:'al_high'}"),
          Document.parse("{_id:'p2',id:'p2',plant_name:'SecretPlant',region:'east',alert_id:'al_low'}")));
      database.getCollection(fixture.alertClass()).insertMany(List.of(
          Document.parse("{_id:'al_high',id:'al_high',severity:'high'}"),
          Document.parse("{_id:'al_low',id:'al_low',severity:'low'}")));
      try {
        DataAdapterConnection connection = new DataAdapterConnection();
        connection.putString("url", url);
        InterfaceReadContract.verify(fixture,
            model -> new MongoAdapter(connection, model));
      } finally {
        database.getCollection(fixture.airportClass()).drop();
        database.getCollection(fixture.plantClass()).drop();
        database.getCollection(fixture.alertClass()).drop();
      }
    }
  }
}
