package io.ontomato.dataengine.test;

import java.util.Properties;
import java.util.UUID;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.datasource.DriverManagerDataSource;

/** Each test owns a schema in the disposable CI database. */
public final class PostgresTestDatabase implements AutoCloseable {
    private String schema;
    private DriverManagerDataSource dataSource;
    private JdbcTemplate jdbc;

    public JdbcTemplate open() {
        close();
        String url = System.getenv("ONTOMATO_TEST_POSTGRES_URL");
        if (url == null || url.isBlank()) {
            throw new IllegalStateException("Set ONTOMATO_TEST_POSTGRES_URL to a disposable PostgreSQL database");
        }
        dataSource = new DriverManagerDataSource(url,
                System.getenv("ONTOMATO_TEST_POSTGRES_USER"), System.getenv("ONTOMATO_TEST_POSTGRES_PASSWORD"));
        schema = "test_" + UUID.randomUUID().toString().replace("-", "");
        new JdbcTemplate(dataSource).execute("CREATE SCHEMA " + schema);
        var properties = new Properties();
        properties.setProperty("currentSchema", schema);
        dataSource.setConnectionProperties(properties);
        jdbc = new JdbcTemplate(dataSource);
        return jdbc;
    }

    public DriverManagerDataSource dataSource() {
        return dataSource;
    }

    @Override
    public void close() {
        if (jdbc != null) {
            jdbc.execute("DROP SCHEMA " + schema + " CASCADE");
            jdbc = null;
        }
    }
}
