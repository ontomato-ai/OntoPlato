package io.ontomato.dataengine.upgrade;

import org.springframework.beans.factory.InitializingBean;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import lombok.RequiredArgsConstructor;

/**
 * Adds the internal Key column to sys_domain_membership of a database created before it existed. The JDBC initializer
 * creates missing tables with every column but never changes an existing table, and sites are updated by replacing
 * the image, so the column is added here at startup, after the tables exist and before requests are served. Existing
 * memberships start without an internal Key; the workbench server asks for one when the member next uses a feature
 * that needs it.
 */
@Component
@DependsOn("jdbcInitDb")
@RequiredArgsConstructor
public class InternalApiKeyColumnUpgrade implements InitializingBean {

    private final JdbcTemplate jdbcTemplate;

    @Override
    public void afterPropertiesSet() {
        jdbcTemplate.execute(
                "ALTER TABLE sys_domain_membership ADD COLUMN IF NOT EXISTS internal_api_key_hash VARCHAR(255)");
    }
}
