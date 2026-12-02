package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.*;

import java.io.IOException;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.TreeSet;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import java.util.stream.Collectors;
import org.junit.jupiter.api.Test;

/**
 * Architecture guard ensuring every backend table created anywhere in data-engine-core or
 * data-engine-enterprise is classified in {@link DomainDataTable} or {@link DomainDataTable#NON_DOMAIN_TABLES}.
 */
class DomainDataTableGuardTest {
    private static final Pattern CREATE_TABLE = Pattern.compile(
            "CREATE\\s+TABLE(?:\\s+IF\\s+NOT\\s+EXISTS)?\\s+\"?([a-zA-Z0-9_]+)\"?\\s*\\(",
            Pattern.CASE_INSENSITIVE);
    private static final Pattern TABLE_CONST = Pattern.compile(
            "(?:TABLE_NAME|VERSION_TABLE|EVENT_TABLE|\\bTABLE)\\s*=\\s*\"([a-zA-Z0-9_]+)\"");
    private static final Pattern DAO_ENTITY = Pattern.compile(
            "extends\\s+AbsJdbcBaseDao<([A-Za-z0-9_]+),");

    @Test
    void singleSourceInventoryCoversEveryBackendTableWithoutOverlapOrOmission() throws IOException {
        Set<String> domainTables = DomainDataTable.DOMAIN_DELETE_ORDER.stream()
                .map(DomainDataTable::key)
                .collect(Collectors.toCollection(TreeSet::new));
        assertEquals(DomainDataTable.values().length, domainTables.size(),
                "Every DomainDataTable constant must appear once in DOMAIN_DELETE_ORDER");
        assertEquals(20, DomainDataTable.CONFIG_PACKAGE_TABLES.size(),
                "Domain config package v3 must retain its exact 20 tables");
        for (String table : domainTables) {
            assertFalse(DomainDataTable.NON_DOMAIN_TABLES.contains(table),
                    "Table cannot be in both DomainDataTable and NON_DOMAIN_TABLES: " + table);
        }

        Path repoRoot = findRepoRoot();
        Set<String> discovered = new TreeSet<>();
        for (String rel : List.of("packages/data-engine-core/src/main", "packages/data-engine-enterprise/src/main")) {
            Path root = repoRoot.resolve(rel);
            assertTrue(Files.isDirectory(root), "Expected source root: " + root);
            try (var stream = Files.walk(root)) {
                for (Path file : stream.filter(Files::isRegularFile).toList()) {
                    String name = file.getFileName().toString();
                    if (!name.endsWith(".java") && !name.endsWith(".sql")) continue;
                    String text = Files.readString(file);
                    Matcher create = CREATE_TABLE.matcher(text);
                    while (create.find()) {
                        String tbl = create.group(1).toLowerCase(Locale.ROOT);
                        if (!tbl.equals("if") && !tbl.equals("not")) discovered.add(tbl);
                    }
                    if (text.contains("CREATE TABLE")) {
                        Matcher c = TABLE_CONST.matcher(text);
                        while (c.find()) discovered.add(c.group(1).toLowerCase(Locale.ROOT));
                    }
                    Matcher dao = DAO_ENTITY.matcher(text);
                    while (dao.find()) {
                        discovered.add(camelToSnake(dao.group(1)));
                    }
                }
            }
        }

        Set<String> classified = new HashSet<>(domainTables);
        classified.addAll(DomainDataTable.NON_DOMAIN_TABLES);
        List<String> missing = discovered.stream()
                .filter(t -> !classified.contains(t))
                .sorted()
                .toList();
        assertEquals(List.of(), missing,
                "Every backend table must be classified in DomainDataTable or DomainDataTable.NON_DOMAIN_TABLES");
    }

    private static Path findRepoRoot() {
        Path dir = Path.of("").toAbsolutePath();
        while (dir != null) {
            if (Files.isDirectory(dir.resolve("packages/data-engine-core/src/main"))) return dir;
            dir = dir.getParent();
        }
        throw new IllegalStateException("Could not locate OntoPlato repository root");
    }

    private static String camelToSnake(String name) {
        return name.replaceAll("([a-z0-9])([A-Z])", "$1_$2")
                .replaceAll("([A-Z]+)([A-Z][a-z])", "$1_$2")
                .toLowerCase(Locale.ROOT);
    }
}
