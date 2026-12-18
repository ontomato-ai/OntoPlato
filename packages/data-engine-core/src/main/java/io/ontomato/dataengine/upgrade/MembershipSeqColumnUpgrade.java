package io.ontomato.dataengine.upgrade;

import org.springframework.beans.factory.InitializingBean;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;

import lombok.RequiredArgsConstructor;

@Component
@DependsOn("jdbcInitDb")
@RequiredArgsConstructor
public class MembershipSeqColumnUpgrade implements InitializingBean {
    private final JdbcTemplate jdbcTemplate;

    @Override
    public void afterPropertiesSet() {
        jdbcTemplate.execute("ALTER TABLE sys_domain_membership ADD COLUMN IF NOT EXISTS membership_seq BIGSERIAL NOT NULL");
    }
}
