package io.ontomato.dataengine.dao.sys;

import java.util.Optional;

import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Repository;

import jakarta.annotation.PostConstruct;

/** The deployment-wide browser tab appearance. Empty values mean the edition defaults. */
@Repository
public class SiteAppearanceDao {

    public static final String TABLE = "sys_site_appearance";

    public record SiteAppearance(String title, String favicon) {}

    private final JdbcTemplate jdbc;

    public SiteAppearanceDao(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    @PostConstruct
    public void createTable() {
        jdbc.execute("CREATE TABLE IF NOT EXISTS " + TABLE + " ("
                + "sole boolean PRIMARY KEY DEFAULT TRUE CHECK(sole), "
                + "title TEXT NOT NULL, "
                + "favicon TEXT NOT NULL)");
    }

    public Optional<SiteAppearance> read() {
        return jdbc.query("SELECT title, favicon FROM " + TABLE + " WHERE sole = true",
                (row, n) -> new SiteAppearance(row.getString("title"), row.getString("favicon"))).stream().findFirst();
    }

    public void save(SiteAppearance appearance) {
        jdbc.update("INSERT INTO " + TABLE + " (sole, title, favicon) VALUES (true, ?, ?) "
                + "ON CONFLICT (sole) DO UPDATE SET title = EXCLUDED.title, favicon = EXCLUDED.favicon",
                appearance.title(), appearance.favicon());
    }
}
