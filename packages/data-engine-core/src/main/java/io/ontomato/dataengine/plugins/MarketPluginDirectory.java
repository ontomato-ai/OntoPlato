package io.ontomato.dataengine.plugins;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.plugins.ExternalJarLoader.Contract;
import io.ontomato.dataengine.plugins.ExternalJarLoader.DirectoryInspection;
import io.ontomato.dataengine.service.identityplugin.IdentityPluginConfig;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.nio.file.AtomicMoveNotSupportedException;
import java.nio.file.Files;
import java.nio.file.LinkOption;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * Shared filesystem, checksum, inspection, and two-column runtime-state helpers
 * for deployment-scoped Java plugin directories (identity plugins and data adapters).
 */
public final class MarketPluginDirectory {
    public static final String MARKET_MANIFEST_NAME = "ontoplato-market.json";
    private static final Pattern IDENTITY_ID = Pattern.compile(IdentityPluginConfig.ID_PATTERN);
    private static final Pattern ADAPTER_DIR = Pattern.compile("[a-z0-9][a-z0-9._-]{0,62}");
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HexFormat HEX = HexFormat.of();

    private MarketPluginDirectory() {}

    public record ManifestMetadata(String id, String version, String checksum, String title) {}

    public record StartupSnapshot(
            String pluginId,
            boolean directoryPresentAtStartup,
            String runtimeStatus,
            String nativeStatus,
            String loadedMarketId,
            String loadedVersion,
            String loadedChecksum,
            String startupChecksum,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            String failureReason,
            List<String> capabilities,
            List<String> adapterTypes) {}

    public record DiskSnapshot(
            boolean exists,
            String checksum,
            String version,
            String marketId,
            String title,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            String problem,
            boolean incompatibleApiVersion,
            List<String> providerClasses) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PluginRuntimeStatus(
            String kind,
            String pluginId,
            String runtimeStatus,
            String nativeStatus,
            String loadedMarketId,
            String loadedVersion,
            String loadedChecksum,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            String failureReason,
            List<String> capabilities,
            List<String> adapterTypes,
            String pendingStatus,
            boolean diskPresent,
            String diskMarketId,
            String diskVersion,
            String diskChecksum,
            boolean restartRequired) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PluginIssue(String code, String message, String reference, String resolution) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record AdoptableDirectory(
            String assetId,
            String label,
            String version,
            String digest,
            List<String> members,
            String marketId,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            boolean spiCompatible) {}

    public static boolean isValidIdentityPluginId(String id) {
        return id != null && IDENTITY_ID.matcher(id).matches();
    }

    public static boolean isValidDataAdapterDirName(String name) {
        return name != null && ADAPTER_DIR.matcher(name).matches() && !name.contains("..");
    }

    public static boolean isValidRelativeFilePath(String path) {
        if (path == null || path.isEmpty() || path.startsWith("/") || path.endsWith("/")
                || path.contains("\\") || MARKET_MANIFEST_NAME.equals(path)) {
            return false;
        }
        for (int i = 0; i < path.length(); i++) {
            if (Character.isISOControl(path.charAt(i))) {
                return false;
            }
        }
        String[] segments = path.split("/", -1);
        for (String segment : segments) {
            if (segment.isEmpty() || ".".equals(segment) || "..".equals(segment)) {
                return false;
            }
        }
        return true;
    }

    public static Path resolvePluginChild(Path root, String dirName) {
        Path normalizedRoot = root.toAbsolutePath().normalize();
        Path child = normalizedRoot.resolve(dirName).normalize();
        if (!child.startsWith(normalizedRoot) || !normalizedRoot.equals(child.getParent())) {
            throw new IllegalArgumentException("Plugin directory escapes root: " + dirName);
        }
        return child;
    }

    public static List<Path> listPluginSubdirectories(Path root) {
        if (root == null || Files.notExists(root) || !Files.isDirectory(root)) {
            return List.of();
        }
        try (var entries = Files.list(root)) {
            return entries
                    .filter(path -> Files.isDirectory(path, LinkOption.NOFOLLOW_LINKS))
                    .filter(path -> !path.getFileName().toString().startsWith("."))
                    .sorted(Comparator.comparing(path -> path.getFileName().toString()))
                    .toList();
        } catch (IOException e) {
            throw new UncheckedIOException("Cannot list plugin root " + root, e);
        }
    }

    /**
     * Computes the canonical market payload checksum over a directory on disk, matching
     * {@code marketPayloadChecksum} in workbench-server (excluding {@code ontoplato-market.json}).
     */
    public static String computePayloadChecksum(Path directory) throws IOException {
        if (directory == null || !Files.isDirectory(directory)) {
            return null;
        }
        record Entry(byte[] pathBytes, Path file) {}
        List<Entry> entries = new ArrayList<>();
        try (var walk = Files.walk(directory)) {
            for (Path path : walk.toList()) {
                if (!Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS)) {
                    continue;
                }
                String relative = directory.relativize(path).toString().replace('\\', '/');
                if (MARKET_MANIFEST_NAME.equals(relative)) {
                    continue;
                }
                entries.add(new Entry(relative.getBytes(StandardCharsets.UTF_8), path));
            }
        }
        entries.sort((left, right) -> Arrays.compareUnsigned(left.pathBytes(), right.pathBytes()));
        MessageDigest digest = sha256();
        ByteBuffer lengthBuf = ByteBuffer.allocate(8);
        for (Entry entry : entries) {
            byte[] payload = Files.readAllBytes(entry.file());
            updateLengthPrefixed(digest, lengthBuf, entry.pathBytes());
            updateLengthPrefixed(digest, lengthBuf, payload);
        }
        return "sha256:" + HEX.formatHex(digest.digest());
    }

    /**
     * Computes the canonical market payload checksum over an in-memory map of relative paths to bytes
     * (excluding {@code ontoplato-market.json}).
     */
    public static String computePayloadChecksum(Map<String, byte[]> files) {
        record Entry(byte[] pathBytes, byte[] content) {}
        List<Entry> entries = new ArrayList<>(files.size());
        for (var entry : files.entrySet()) {
            if (MARKET_MANIFEST_NAME.equals(entry.getKey())) {
                continue;
            }
            entries.add(new Entry(entry.getKey().getBytes(StandardCharsets.UTF_8), entry.getValue()));
        }
        entries.sort((left, right) -> Arrays.compareUnsigned(left.pathBytes(), right.pathBytes()));
        MessageDigest digest = sha256();
        ByteBuffer lengthBuf = ByteBuffer.allocate(8);
        for (Entry entry : entries) {
            updateLengthPrefixed(digest, lengthBuf, entry.pathBytes());
            updateLengthPrefixed(digest, lengthBuf, entry.content());
        }
        return "sha256:" + HEX.formatHex(digest.digest());
    }

    public static Optional<ManifestMetadata> readManifestMetadata(Path directory) {
        if (directory == null) {
            return Optional.empty();
        }
        Path manifestFile = directory.resolve(MARKET_MANIFEST_NAME);
        if (!Files.isRegularFile(manifestFile, LinkOption.NOFOLLOW_LINKS)) {
            return Optional.empty();
        }
        try {
            JsonNode root = JSON.readTree(Files.readString(manifestFile, StandardCharsets.UTF_8));
            if (root == null || !root.isObject()) {
                return Optional.empty();
            }
            return Optional.of(new ManifestMetadata(
                    textOrNull(root, "id"),
                    textOrNull(root, "version"),
                    textOrNull(root, "checksum"),
                    textOrNull(root, "title")));
        } catch (IOException e) {
            return Optional.empty();
        }
    }

    public static DiskSnapshot inspectLiveDisk(Path directory, Contract contract) {
        if (directory == null || !Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)) {
            return new DiskSnapshot(false, null, null, null, null, null, null, contract.version(), null, false, List.of());
        }
        String checksum;
        try {
            checksum = computePayloadChecksum(directory);
        } catch (IOException e) {
            return new DiskSnapshot(true, null, null, null, null, null, null, contract.version(),
                    "Cannot read plugin directory: " + e.getMessage(), false, List.of());
        }
        ManifestMetadata manifest = readManifestMetadata(directory).orElse(null);
        DirectoryInspection inspection = ExternalJarLoader.inspectDirectoryReadOnly(directory, contract);
        String version = firstNonBlank(
                manifest == null ? null : manifest.version(),
                inspection.implementationVersion());
        return new DiskSnapshot(
                true,
                checksum,
                version,
                manifest == null ? null : manifest.id(),
                manifest == null ? null : manifest.title(),
                inspection.jarName(),
                inspection.declaredApiVersion(),
                inspection.expectedApiVersion(),
                inspection.problem(),
                inspection.incompatibleApiVersion(),
                inspection.providerClasses());
    }

    /**
     * Compares startup-processed state against the live on-disk directory to produce
     * the two-column runtime and pending-restart truth model.
     *
     * <p>When this startup already processed the exact same directory checksum and failed,
     * {@code pendingStatus} stays {@code "active"} so startup failures are never masked
     * as "pending restart".</p>
     */
    public static PluginRuntimeStatus buildRuntimeStatus(
            String kind,
            String pluginId,
            StartupSnapshot startup,
            DiskSnapshot disk,
            int expectedApiVersion) {
        String pendingStatus = resolvePendingStatus(startup, disk);
        boolean restartRequired = !"active".equals(pendingStatus);
        if (startup == null) {
            return new PluginRuntimeStatus(
                    kind,
                    pluginId,
                    "not_found",
                    "NOT_FOUND",
                    null,
                    null,
                    null,
                    disk.jarName(),
                    disk.declaredApiVersion(),
                    expectedApiVersion,
                    null,
                    "identity-plugin".equals(kind) ? List.of() : null,
                    "data-adapter".equals(kind) ? List.of() : null,
                    pendingStatus,
                    disk.exists(),
                    disk.marketId(),
                    disk.version(),
                    disk.checksum(),
                    restartRequired);
        }
        return new PluginRuntimeStatus(
                kind,
                pluginId,
                startup.runtimeStatus(),
                startup.nativeStatus(),
                startup.loadedMarketId(),
                startup.loadedVersion(),
                startup.loadedChecksum(),
                startup.jarName(),
                startup.declaredApiVersion(),
                startup.expectedApiVersion(),
                startup.failureReason(),
                startup.capabilities(),
                startup.adapterTypes(),
                pendingStatus,
                disk.exists(),
                disk.marketId(),
                disk.version(),
                disk.checksum(),
                restartRequired);
    }

    public static String resolvePendingStatus(StartupSnapshot startup, DiskSnapshot disk) {
        if (startup == null || !startup.directoryPresentAtStartup()) {
            return disk.exists() ? "pending_enable" : "active";
        }
        if (!disk.exists()) {
            return "pending_remove";
        }
        if (Objects.equals(startup.startupChecksum(), disk.checksum())) {
            return "active";
        }
        return "pending_replace";
    }

    public static Path writeTempInspectionDirectory(String prefix, Map<String, byte[]> files) throws IOException {
        Path temp = Files.createTempDirectory(prefix);
        try {
            writeFilesInto(temp, files, null);
            return temp;
        } catch (IOException | RuntimeException e) {
            deleteRecursivelyQuietly(temp);
            throw e;
        }
    }

    public static final class DirectorySwap {
        private final Path target;
        private final Path backup;
        private boolean finalized;

        private DirectorySwap(Path target, Path backup) {
            this.target = target;
            this.backup = backup;
        }

        public void commit() {
            if (finalized) return;
            finalized = true;
            if (backup != null) {
                deleteRecursivelyQuietly(backup);
            }
        }

        public void rollback() {
            if (finalized) return;
            finalized = true;
            deleteRecursivelyQuietly(target);
            if (backup != null && Files.exists(backup, LinkOption.NOFOLLOW_LINKS)) {
                try {
                    moveDirectory(backup, target);
                } catch (IOException ignored) {
                    // Best-effort restore after downstream database rollback.
                }
            }
        }
    }

    /**
     * Stages all plugin files and {@code ontoplato-market.json} in a hidden sibling directory
     * under {@code root}, then swaps it into {@code root/<dirName>/}.
     */
    public static DirectorySwap stageAndReplace(
            Path root,
            String dirName,
            Map<String, byte[]> files,
            String manifestJson) throws IOException {
        Files.createDirectories(root);
        Path target = resolvePluginChild(root, dirName);
        String token = UUID.randomUUID().toString();
        Path stage = resolvePluginChild(root, ".market-stage-" + dirName + "-" + token);
        Path backup = resolvePluginChild(root, ".market-backup-" + dirName + "-" + token);
        boolean hadPrevious = Files.exists(target, LinkOption.NOFOLLOW_LINKS);
        boolean movedOldToBackup = false;
        try {
            Files.createDirectories(stage);
            writeFilesInto(stage, files, manifestJson);
            if (hadPrevious) {
                moveDirectory(target, backup);
                movedOldToBackup = true;
            }
            moveDirectory(stage, target);
            return new DirectorySwap(target, movedOldToBackup ? backup : null);
        } catch (IOException | RuntimeException e) {
            deleteRecursivelyQuietly(stage);
            if (movedOldToBackup && !Files.exists(target, LinkOption.NOFOLLOW_LINKS)
                    && Files.exists(backup, LinkOption.NOFOLLOW_LINKS)) {
                try {
                    moveDirectory(backup, target);
                } catch (IOException suppressed) {
                    e.addSuppressed(suppressed);
                }
            }
            throw e;
        }
    }

    /**
     * Atomically moves {@code root/<dirName>/} aside into a hidden backup directory so removal
     * can be committed after database deletion or rolled back if the database operation fails.
     */
    public static DirectorySwap stageRemoval(Path root, String dirName) throws IOException {
        Path target = resolvePluginChild(root, dirName);
        if (!Files.exists(target, LinkOption.NOFOLLOW_LINKS)) {
            return new DirectorySwap(target, null);
        }
        Path backup = resolvePluginChild(root, ".market-remove-" + dirName + "-" + UUID.randomUUID());
        moveDirectory(target, backup);
        return new DirectorySwap(target, backup);
    }

    public static void deleteRecursivelyQuietly(Path path) {
        if (path == null || !Files.exists(path, LinkOption.NOFOLLOW_LINKS)) {
            return;
        }
        try (var walk = Files.walk(path)) {
            for (Path entry : walk.sorted(Comparator.reverseOrder()).toList()) {
                Files.deleteIfExists(entry);
            }
        } catch (IOException ignored) {
            // Cleanup of temporary staging/backup directories is best-effort.
        }
    }

    public static String firstNonBlank(String... values) {
        for (String value : values) {
            if (value != null && !value.isBlank()) {
                return value.trim();
            }
        }
        return null;
    }

    private static void writeFilesInto(Path directory, Map<String, byte[]> files, String manifestJson) throws IOException {
        Path normalizedDir = directory.toAbsolutePath().normalize();
        for (var entry : files.entrySet()) {
            String rel = entry.getKey();
            if (!isValidRelativeFilePath(rel)) {
                throw new IllegalArgumentException("Invalid plugin file path: " + rel);
            }
            Path dest = normalizedDir.resolve(rel).normalize();
            if (!dest.startsWith(normalizedDir)) {
                throw new IllegalArgumentException("Plugin file escapes directory: " + rel);
            }
            Path parent = dest.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
            }
            Files.write(dest, entry.getValue());
        }
        if (manifestJson != null && !manifestJson.isBlank()) {
            Files.writeString(normalizedDir.resolve(MARKET_MANIFEST_NAME), manifestJson, StandardCharsets.UTF_8);
        }
    }

    private static void moveDirectory(Path source, Path target) throws IOException {
        try {
            Files.move(source, target, StandardCopyOption.ATOMIC_MOVE);
        } catch (AtomicMoveNotSupportedException fallback) {
            Files.move(source, target);
        }
    }

    private static MessageDigest sha256() {
        try {
            return MessageDigest.getInstance("SHA-256");
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException("SHA-256 digest is unavailable", e);
        }
    }

    private static void updateLengthPrefixed(MessageDigest digest, ByteBuffer lengthBuf, byte[] data) {
        lengthBuf.clear();
        lengthBuf.putLong(data.length);
        digest.update(lengthBuf.array(), 0, 8);
        digest.update(data);
    }

    private static String textOrNull(JsonNode node, String field) {
        JsonNode value = node.get(field);
        if (value == null || !value.isTextual()) {
            return null;
        }
        String trimmed = value.asText().trim();
        return trimmed.isEmpty() ? null : trimmed;
    }
}
