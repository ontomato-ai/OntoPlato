package io.ontomato.dataengine.upgrade;
import org.springframework.beans.factory.InitializingBean;
import org.springframework.context.annotation.DependsOn;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Component;
@Component
@DependsOn("applicationCatalogUpgrade")
public class ApplicationIdentityUpgrade implements InitializingBean {
    private final JdbcTemplate jdbc;
    public ApplicationIdentityUpgrade(JdbcTemplate jdbc) { this.jdbc = jdbc; }
    public void afterPropertiesSet() {
        jdbc.execute("""
            CREATE TABLE IF NOT EXISTS sys_account_deletion_event(sequence bigserial PRIMARY KEY,user_id varchar(128) NOT NULL,occurred_at timestamptz NOT NULL DEFAULT now());
            DELETE FROM sys_application WHERE id IN ('platform','workbench','governance');
            """);
    }
}
