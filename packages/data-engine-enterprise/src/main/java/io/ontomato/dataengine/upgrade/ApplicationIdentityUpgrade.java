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
            DELETE FROM sys_application WHERE id IN ('platform','workbench','governance');
            """);
    }
}
