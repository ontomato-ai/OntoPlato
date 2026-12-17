package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.*;

import io.ontomato.dataengine.applications.ApplicationShareLinkRepository.Link;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import org.junit.jupiter.api.Test;

class ApplicationShareLinkRepositoryPostgresTest extends PostgresTestDatabase {
    @Test
    void externalRequestsShareOneMinuteBucketPerLink() {
        jdbc.execute("CREATE TABLE sys_domain (id varchar(64) PRIMARY KEY)");
        jdbc.update("INSERT INTO sys_domain (id) VALUES ('domain')");
        var links = new ApplicationShareLinkRepository(jdbc);
        links.initialize();
        links.create(link("first"), "a".repeat(64));
        links.create(link("second"), "b".repeat(64));

        for (int index = 0; index < 600; index++) assertTrue(links.countRequest("first", 60_000, 600));
        assertFalse(links.countRequest("first", 60_000, 600));
        assertTrue(links.countRequest("second", 60_000, 600));
        assertTrue(links.countRequest("first", 120_000, 600));

        var first = links.find("a".repeat(64));
        assertEquals(601, first.accessCount());
        assertEquals(120_000L, first.lastAccessAt());
        assertEquals(1, links.find("b".repeat(64)).accessCount());
    }

    private static Link link(String id) {
        return new Link(id, "domain", "app", "/applications/app", "reader", "creator", null, null, 0, 0, null);
    }
}
