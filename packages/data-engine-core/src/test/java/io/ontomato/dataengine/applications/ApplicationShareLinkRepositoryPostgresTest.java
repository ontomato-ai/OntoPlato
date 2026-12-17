package io.ontomato.dataengine.applications;

import static org.junit.jupiter.api.Assertions.*;

import io.ontomato.dataengine.applications.ApplicationShareLinkRepository.Link;
import io.ontomato.dataengine.test.PostgresTestDatabase;
import java.util.List;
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

    @Test
    void managementQueriesAndRevocationKeepTheirDomainAndCreatorBoundaries() {
        jdbc.execute("CREATE TABLE sys_domain (id varchar(64) PRIMARY KEY)");
        jdbc.update("INSERT INTO sys_domain (id) VALUES ('domain'), ('other-domain')");
        var links = new ApplicationShareLinkRepository(jdbc);
        links.initialize();
        links.create(link("own"), "a".repeat(64));
        links.create(new Link("other", "domain", "app", "/start", "reader", "other", null, null, 0, 0, null), "b".repeat(64));
        links.create(new Link("external", "other-domain", "app", "/start", "reader", "creator", null, null, 0, 0, null), "c".repeat(64));

        assertEquals(List.of("own"), links.list("domain", "creator", 0, 50).stream().map(Link::id).toList());
        assertEquals(List.of("own", "other"), links.list("domain", null, 0, 50).stream().map(Link::id).toList());
        assertFalse(links.revoke("other", "domain", "creator", false, 100));
        assertFalse(links.revoke("external", "domain", "creator", true, 100));
        assertTrue(links.revoke("own", "domain", "creator", false, 100));
        assertTrue(links.revoke("other", "domain", "admin", true, 200));
        assertEquals(100L, links.find("a".repeat(64)).revokedAt());
        assertEquals(200L, links.find("b".repeat(64)).revokedAt());
        assertNull(links.find("c".repeat(64)).revokedAt());
    }

    private static Link link(String id) {
        return new Link(id, "domain", "app", "/applications/app", "reader", "creator", null, null, 0, 0, null);
    }
}
