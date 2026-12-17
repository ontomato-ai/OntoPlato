package io.ontomato.dataengine.applications;

import jakarta.annotation.PostConstruct;
import java.util.List;
import org.springframework.context.annotation.DependsOn;
import org.springframework.dao.support.DataAccessUtils;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;
import org.springframework.stereotype.Repository;

@Repository
@DependsOn("jdbcInitDb")
public class ApplicationShareLinkRepository {
    public record Link(String id, String domainId, String applicationId, String startAddress,
                       String executionUserId, String creatorId, Long expiresAt, Long revokedAt,
                       long createdAt, long accessCount, Long lastAccessAt) {}

    private static final RowMapper<Link> LINK = (rs, index) -> new Link(
            rs.getString("id"), rs.getString("domain_id"), rs.getString("application_id"),
            rs.getString("start_address"), rs.getString("execution_user_id"), rs.getString("creator_id"),
            rs.getObject("expires_at", Long.class), rs.getObject("revoked_at", Long.class),
            rs.getLong("created_at"), rs.getLong("access_count") + rs.getLong("minute_count"),
            rs.getObject("access_minute", Long.class));

    private final JdbcTemplate jdbc;

    public ApplicationShareLinkRepository(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @PostConstruct
    void initialize() {
        jdbc.execute("""
                CREATE TABLE IF NOT EXISTS application_share_link (
                    id varchar(64) PRIMARY KEY,
                    token_hash char(64) NOT NULL UNIQUE,
                    domain_id varchar(64) NOT NULL REFERENCES sys_domain(id),
                    application_id varchar(128) NOT NULL,
                    start_address text NOT NULL,
                    execution_user_id varchar(64) NOT NULL,
                    creator_id varchar(64) NOT NULL,
                    expires_at bigint,
                    revoked_at bigint,
                    created_at bigint NOT NULL,
                    access_count bigint NOT NULL DEFAULT 0,
                    access_minute bigint,
                    minute_count integer NOT NULL DEFAULT 0
                )
                """);
        jdbc.execute("""
                CREATE INDEX IF NOT EXISTS application_share_link_domain_created_idx
                ON application_share_link (domain_id, created_at DESC, id DESC)
                """);
        jdbc.execute("""
                CREATE INDEX IF NOT EXISTS application_share_link_creator_created_idx
                ON application_share_link (domain_id, creator_id, created_at DESC, id DESC)
                """);
    }

    void create(Link link, String hash) {
        jdbc.update("""
                INSERT INTO application_share_link (id, token_hash, domain_id, application_id,
                    start_address, execution_user_id, creator_id, expires_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, link.id(), hash, link.domainId(), link.applicationId(), link.startAddress(),
                link.executionUserId(), link.creatorId(), link.expiresAt(), link.createdAt());
    }

    Link find(String hash) {
        return DataAccessUtils.singleResult(jdbc.query(
                "SELECT * FROM application_share_link WHERE token_hash = ?", LINK, hash));
    }

    List<Link> list(String domain, String creator, int page, int size) {
        long offset = (page - 1L) * size;
        return creator == null
                ? jdbc.query("""
                        SELECT * FROM application_share_link WHERE domain_id = ?
                        ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?
                        """, LINK, domain, size, offset)
                : jdbc.query("""
                        SELECT * FROM application_share_link WHERE domain_id = ? AND creator_id = ?
                        ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?
                        """, LINK, domain, creator, size, offset);
    }

    boolean revoke(String id, String domain, String actor, boolean administrator, long now) {
        return jdbc.update("""
                UPDATE application_share_link SET revoked_at = ?
                WHERE id = ? AND domain_id = ? AND revoked_at IS NULL AND (? OR creator_id = ?)
                """, now, id, domain, administrator, actor) == 1;
    }

    /** The minute bucket admits HTTP requests only. Internal reads never update this row. */
    boolean countRequest(String id, long minute, int limit) {
        return jdbc.update("""
                UPDATE application_share_link SET
                    access_count = access_count + CASE WHEN access_minute = ? THEN 0 ELSE minute_count END,
                    minute_count = CASE WHEN access_minute = ? THEN minute_count + 1 ELSE 1 END,
                    access_minute = ?
                WHERE id = ? AND (access_minute IS DISTINCT FROM ? OR minute_count < ?)
                """, minute, minute, minute, id, minute, limit) == 1;
    }
}
