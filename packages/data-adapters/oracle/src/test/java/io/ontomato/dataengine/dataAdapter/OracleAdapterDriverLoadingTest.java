package io.ontomato.dataengine.dataAdapter;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;

import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.sql.Connection;
import java.sql.SQLException;
import java.util.Map;
import java.util.jar.JarEntry;
import java.util.jar.JarOutputStream;
import javax.tools.JavaCompiler;
import javax.tools.ToolProvider;

import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.io.TempDir;

class OracleAdapterDriverLoadingTest {

	@Test
	void missingDriverProducesActionableMessage(@TempDir Path driversDir) {
		String previous = System.setProperty("ontomato.jdbc.driversDir", driversDir.toString());
		try {
			DataAdapterConnection conn = new DataAdapterConnection();
			conn.putString("url", "jdbc:oracle:thin:@127.0.0.1:1521/ORCL");
			conn.putString("user", "system");
			conn.putString("password", "secret");
			OracleAdapter adapter = new OracleAdapter(conn, Map.of());

			SQLException error = assertThrows(SQLException.class, adapter::openConnection);
			assertTrue(error.getMessage().contains("oracle.jdbc.OracleDriver"), error.getMessage());
			assertTrue(error.getMessage().contains("backend_data/drivers/"), error.getMessage());
			assertTrue(error.getMessage().contains("/deploy/drivers/"), error.getMessage());
		} finally {
			restoreDriversDir(previous);
		}
	}

	@Test
	void loadsDriverDynamicallyFromMountedDriversDirectory(@TempDir Path tempDir) throws Exception {
		Path driversDir = tempDir.resolve("drivers");
		Files.createDirectories(driversDir);
		buildFakeDriverJar(tempDir, driversDir.resolve("fake-oracle-driver.jar"), "oracle.jdbc", "OracleDriver", "jdbc:oracle:");

		String previous = System.setProperty("ontomato.jdbc.driversDir", driversDir.toString());
		try {
			DataAdapterConnection conn = new DataAdapterConnection();
			conn.putString("url", "jdbc:oracle:thin:@127.0.0.1:1521/ORCL");
			conn.putString("user", "system");
			conn.putString("password", "secret");
			OracleAdapter adapter = new OracleAdapter(conn, Map.of());

			try (Connection opened = adapter.openConnection()) {
				assertNotNull(opened);
				assertEquals("jdbc:oracle:thin:@127.0.0.1:1521/ORCL", opened.getClientInfo("url"));
				assertEquals("system", opened.getClientInfo("user"));
			}
		} finally {
			restoreDriversDir(previous);
		}
	}

	private static void restoreDriversDir(String previous) {
		if (previous == null) {
			System.clearProperty("ontomato.jdbc.driversDir");
		} else {
			System.setProperty("ontomato.jdbc.driversDir", previous);
		}
	}

	private static void buildFakeDriverJar(Path workDir, Path jarPath, String pkg, String simpleName, String urlPrefix) throws IOException {
		Path srcDir = workDir.resolve("src");
		Path outDir = workDir.resolve("classes");
		Path pkgDir = srcDir.resolve(pkg.replace('.', '/'));
		Files.createDirectories(pkgDir);
		Files.createDirectories(outDir);

		String source = """
				package %s;
				import java.lang.reflect.Proxy;
				import java.sql.*;
				import java.util.Properties;
				import java.util.logging.Logger;

				public class %s implements Driver {
				    @Override
				    public Connection connect(String url, Properties info) {
				        if (!acceptsURL(url)) return null;
				        return (Connection) Proxy.newProxyInstance(
				                Connection.class.getClassLoader(),
				                new Class<?>[]{Connection.class},
				                (proxy, method, args) -> {
				                    if ("getClientInfo".equals(method.getName()) && args != null && args.length == 1) {
				                        if ("url".equals(args[0])) return url;
				                        if ("user".equals(args[0])) return info == null ? null : info.getProperty("user");
				                    }
				                    if ("close".equals(method.getName())) return null;
				                    if ("isClosed".equals(method.getName())) return false;
				                    return null;
				                });
				    }
				    @Override public boolean acceptsURL(String url) { return url != null && url.startsWith("%s"); }
				    @Override public DriverPropertyInfo[] getPropertyInfo(String url, Properties info) { return new DriverPropertyInfo[0]; }
				    @Override public int getMajorVersion() { return 1; }
				    @Override public int getMinorVersion() { return 0; }
				    @Override public boolean jdbcCompliant() { return false; }
				    @Override public Logger getParentLogger() throws SQLFeatureNotSupportedException { throw new SQLFeatureNotSupportedException(); }
				}
				""".formatted(pkg, simpleName, urlPrefix);

		Path javaFile = pkgDir.resolve(simpleName + ".java");
		Files.writeString(javaFile, source, StandardCharsets.UTF_8);

		JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
		assertNotNull(compiler, "JDK compiler is required for driver loading test");
		int rc = compiler.run(null, null, null, "-d", outDir.toString(), javaFile.toString());
		assertEquals(0, rc, "Compiling fake JDBC driver must succeed");

		String fqcn = pkg + "." + simpleName;
		String relClass = fqcn.replace('.', '/') + ".class";
		try (JarOutputStream jar = new JarOutputStream(Files.newOutputStream(jarPath))) {
			jar.putNextEntry(new JarEntry(relClass));
			jar.write(Files.readAllBytes(outDir.resolve(relClass)));
			jar.closeEntry();

			jar.putNextEntry(new JarEntry("META-INF/services/java.sql.Driver"));
			jar.write((fqcn + "\n").getBytes(StandardCharsets.UTF_8));
			jar.closeEntry();
		}
	}
}
