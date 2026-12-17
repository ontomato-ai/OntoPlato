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
import java.nio.file.NoSuchFileException;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.nio.file.attribute.BasicFileAttributes;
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
import lombok.extern.slf4j.Slf4j;

/**
 * Shared filesystem, checksum, inspection, and two-column runtime-state helpers
 * for deployment-scoped Java plugin directories (identity plugins and data adapters).
 */
@Slf4j
public final class MarketPluginDirectory {
    public static final String MARKET_MANIFEST_NAME = "ontoplato-market.json";
    public static final long MAX_PACKAGE_BYTES = 256L * 1024L * 1024L;
    private static final Pattern IDENTITY_ID = Pattern.compile(IdentityPluginConfig.ID_PATTERN);
    private static final Pattern ADAPTER_DIR = Pattern.compile("[a-z0-9][a-z0-9._-]{0,62}");
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HexFormat HEX = HexFormat.of();

    private MarketPluginDirectory() {}

    public record ManifestMetadata(
            String id,
            String version,
            String checksum,
            String title,
            List<String> provides) {}

    public record StartupSnapshot(
            String pluginId,
            boolean directoryPresentAtStartup,
            String runtimeStatus,
            String nativeStatus,
            String loadedMarketId,
            String loadedVersion,
            String loadedChecksum,
            String startupMarketId,
            String startupVersion,
            String startupChecksum,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            String failureReason,
            List<String> capabilities,
            List<String> adapterTypes) {}

    public record DiskSnapshot(
            boolean exists,
            boolean readable,
            String checksum,
            String version,
            String marketId,
            String title,
            List<String> manifestProvides,
            String jarName,
            String declaredApiVersion,
            int expectedApiVersion,
            List<String> declaredAdapterTypes,
            List<String> inferredStaticTypes,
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
    public record PluginIssue(
            String code,
            String message,
            String reference,
            String resolution,
            Map<String, String> params) {
        public PluginIssue(String code, String message, String reference, String resolution) {
            this(code, message, reference, resolution, null);
        }
    }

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

    /**
     * Resolves an immediate child directory under {@code root} using real-path containment checks
     * and rejecting symbolic links on the root or child entry.
     */
    public static Path resolvePluginChild(Path root, String dirName) {
        if (root == null) {
            throw new IllegalArgumentException("Plugin root directory is required");
        }
        if (Files.isSymbolicLink(root)) {
            throw new IllegalArgumentException("Plugin root directory must not be a symbolic link: " + root);
        }
        Path realRoot = resolveRealRoot(root);
        Path child = realRoot.resolve(dirName).normalize();
        if (!child.startsWith(realRoot) || !realRoot.equals(child.getParent())) {
            throw new IllegalArgumentException("Plugin directory escapes root: " + dirName);
        }
        if (Files.isSymbolicLink(child)) {
            throw new IllegalArgumentException("Plugin directory must not be a symbolic link: " + dirName);
        }
        if (Files.exists(child, LinkOption.NOFOLLOW_LINKS)) {
            try {
                Path realChild = child.toRealPath();
                if (!realRoot.equals(realChild.getParent())) {
                    throw new IllegalArgumentException("Plugin directory real path escapes root: " + dirName);
                }
            } catch (IOException e) {
                throw new UncheckedIOException("Cannot verify plugin directory real path: " + dirName, e);
            }
        }
        return child;
    }

    private static Path resolveRealRoot(Path root) {
        Path normalized = root.toAbsolutePath().normalize();
        if (Files.exists(normalized, LinkOption.NOFOLLOW_LINKS)) {
            if (Files.isSymbolicLink(normalized)) {
                throw new IllegalArgumentException("Plugin root directory must not be a symbolic link: " + root);
            }
            try {
                return normalized.toRealPath();
            } catch (IOException e) {
                throw new UncheckedIOException("Cannot resolve real path of plugin root: " + root, e);
            }
        }
        // Resolve the deepest existing ancestor so OS-level parent links (e.g. /var -> /private/var) are canonicalized.
        Path cursor = normalized;
        List<Path> tail = new ArrayList<>();
        while (cursor != null && Files.notExists(cursor, LinkOption.NOFOLLOW_LINKS)) {
            Path fileName = cursor.getFileName();
            if (fileName != null) {
                tail.add(fileName);
            }
            cursor = cursor.getParent();
        }
        Path base = normalized;
        if (cursor != null) {
            try {
                base = cursor.toRealPath();
            } catch (IOException e) {
                throw new UncheckedIOException("Cannot resolve ancestor of plugin root: " + root, e);
            }
            for (int i = tail.size() - 1; i >= 0; i--) {
                base = base.resolve(tail.get(i));
            }
        }
        return base.normalize();
    }

    public static List<Path> listPluginSubdirectories(Path root) {
        if (root == null || Files.notExists(root, LinkOption.NOFOLLOW_LINKS)) {
            return List.of();
        }
        if (Files.isSymbolicLink(root)) {
            throw new UncheckedIOException(new IOException("Plugin root directory must not be a symbolic link: " + root));
        }
        if (!Files.isDirectory(root, LinkOption.NOFOLLOW_LINKS)) {
            throw new UncheckedIOException(new IOException("Plugin root is not a directory: " + root));
        }
        try (var entries = Files.list(root)) {
            return entries
                    .filter(path -> !path.getFileName().toString().startsWith("."))
                    .filter(path -> Files.isDirectory(path, LinkOption.NOFOLLOW_LINKS)
                            || Files.isSymbolicLink(path))
                    .sorted(Comparator.comparing(path -> path.getFileName().toString()))
                    .toList();
        } catch (IOException e) {
            throw new UncheckedIOException("Cannot list plugin root " + root, e);
        }
    }

    /**
     * Computes the canonical market payload checksum over a directory on disk, matching
     * {@code marketPayloadChecksum} in workbench-server (excluding {@code ontoplato-market.json}).
     * Rejects symbolic links, real-path escapes, and unsupported special files so the verified
     * byte scope is guaranteed to cover every file that can be loaded from the directory.
     */
    public static String computePayloadChecksum(Path directory) throws IOException {
        if (directory == null) {
            return null;
        }
        if (Files.isSymbolicLink(directory)) {
            throw new IOException("Symbolic link is not allowed as a plugin directory: " + directory);
        }
        if (!Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)) {
            return null;
        }
        Path realDir = directory.toRealPath();
        record Entry(byte[] pathBytes, Path file) {}
        List<Entry> entries = new ArrayList<>();
        try (var walk = Files.walk(directory)) {
            for (Path path : walk.toList()) {
                if (Files.isSymbolicLink(path)) {
                    String rel = directory.relativize(path).toString().replace('\\', '/');
                    throw new IOException("Symbolic link is not allowed in plugin directory: " + rel);
                }
                Path realPath = path.toRealPath();
                if (!realPath.startsWith(realDir)) {
                    String rel = directory.relativize(path).toString().replace('\\', '/');
                    throw new IOException("Plugin entry escapes directory: " + rel);
                }
                if (Files.isDirectory(path, LinkOption.NOFOLLOW_LINKS)) {
                    continue;
                }
                if (!Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS)) {
                    String rel = directory.relativize(path).toString().replace('\\', '/');
                    throw new IOException("Unsupported special file in plugin directory: " + rel);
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
        if (directory == null || Files.isSymbolicLink(directory)) {
            return Optional.empty();
        }
        Path manifestFile = directory.resolve(MARKET_MANIFEST_NAME);
        if (Files.isSymbolicLink(manifestFile) || !Files.isRegularFile(manifestFile, LinkOption.NOFOLLOW_LINKS)) {
            return Optional.empty();
        }
        try {
            JsonNode root = JSON.readTree(Files.readString(manifestFile, StandardCharsets.UTF_8));
            if (root == null || !root.isObject()) {
                return Optional.empty();
            }
            List<String> provides = new ArrayList<>();
            JsonNode providesNode = root.get("provides");
            if (providesNode != null && providesNode.isArray()) {
                for (JsonNode item : providesNode) {
                    if (item != null && item.isTextual() && !item.asText().isBlank()) {
                        provides.add(item.asText().trim());
                    }
                }
            }
            return Optional.of(new ManifestMetadata(
                    textOrNull(root, "id"),
                    textOrNull(root, "version"),
                    textOrNull(root, "checksum"),
                    textOrNull(root, "title"),
                    List.copyOf(provides)));
        } catch (IOException e) {
            return Optional.empty();
        }
    }

    public static DiskSnapshot inspectLiveDisk(Path directory, Contract contract) {
        if (directory == null) {
            return missingDisk(contract.version());
        }
        BasicFileAttributes attrs;
        try {
            attrs = Files.readAttributes(directory, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
        } catch (NoSuchFileException missing) {
            return missingDisk(contract.version());
        } catch (IOException e) {
            return unreadableDisk(false, contract.version(), "Cannot inspect plugin directory: " + e.getMessage());
        }
        if (attrs.isSymbolicLink()) {
            return unreadableDisk(true, contract.version(), "Symbolic link is not allowed as a plugin directory");
        }
        if (!attrs.isDirectory()) {
            return unreadableDisk(true, contract.version(), "Expected plugin directory but found non-directory entry");
        }
        String checksum;
        try {
            checksum = computePayloadChecksum(directory);
        } catch (IOException e) {
            return unreadableDisk(true, contract.version(), "Cannot read plugin directory: " + e.getMessage());
        }
        ManifestMetadata manifest = readManifestMetadata(directory).orElse(null);
        DirectoryInspection inspection = ExternalJarLoader.inspectDirectoryReadOnly(directory, contract);
        String version = firstNonBlank(
                manifest == null ? null : manifest.version(),
                inspection.implementationVersion());
        return new DiskSnapshot(
                true,
                true,
                checksum,
                version,
                manifest == null ? null : manifest.id(),
                manifest == null ? null : manifest.title(),
                manifest == null ? List.of() : manifest.provides(),
                inspection.jarName(),
                inspection.declaredApiVersion(),
                inspection.expectedApiVersion(),
                inspection.declaredAdapterTypes(),
                inspection.inferredStaticTypes(),
                inspection.problem(),
                inspection.incompatibleApiVersion(),
                inspection.providerClasses());
    }

    private static DiskSnapshot missingDisk(int expectedApiVersion) {
        return new DiskSnapshot(false, true, null, null, null, null, List.of(),
                null, null, expectedApiVersion, List.of(), List.of(), null, false, List.of());
    }

    private static DiskSnapshot unreadableDisk(boolean exists, int expectedApiVersion, String problem) {
        return new DiskSnapshot(exists, false, null, null, null, null, List.of(),
                null, null, expectedApiVersion, List.of(), List.of(), problem, false, List.of());
    }

    /**
     * Compares startup-processed state against the live on-disk directory to produce
     * the two-column runtime and pending-restart truth model.
     *
     * <p>When this startup already processed the exact same directory identity, version, and
     * checksum and failed, {@code pendingStatus} stays {@code "active"} so startup failures
     * are never masked as "pending restart". When the live directory cannot be read,
     * {@code pendingStatus} is {@code null} instead of falsely reporting {@code "pending_remove"}.</p>
     */
    public static PluginRuntimeStatus buildRuntimeStatus(
            String kind,
            String pluginId,
            StartupSnapshot startup,
            DiskSnapshot disk,
            int expectedApiVersion) {
        String pendingStatus = resolvePendingStatus(startup, disk);
        boolean restartRequired = pendingStatus != null && !"active".equals(pendingStatus);
        if (startup == null) {
            String runtimeStatus = !disk.readable() ? "unavailable" : "not_found";
            String nativeStatus = !disk.readable() ? "UNAVAILABLE" : "NOT_FOUND";
            return new PluginRuntimeStatus(
                    kind,
                    pluginId,
                    runtimeStatus,
                    nativeStatus,
                    null,
                    null,
                    null,
                    disk.jarName(),
                    disk.declaredApiVersion(),
                    expectedApiVersion,
                    !disk.readable() ? disk.problem() : null,
                    "identity-plugin".equals(kind) ? List.of() : null,
                    "data-adapter".equals(kind) ? List.of() : null,
                    pendingStatus,
                    disk.exists(),
                    disk.marketId(),
                    disk.version(),
                    disk.checksum(),
                    restartRequired);
        }
        String failureReason = startup.failureReason() != null
                ? startup.failureReason()
                : (!disk.readable() ? disk.problem() : null);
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
                failureReason,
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
        if (!disk.readable()) {
            return null;
        }
        if (startup == null || !startup.directoryPresentAtStartup()) {
            return disk.exists() ? "pending_enable" : "active";
        }
        if (!disk.exists()) {
            return "pending_remove";
        }
        if (startup.startupChecksum() != null
                && disk.checksum() != null
                && Objects.equals(startup.startupChecksum(), disk.checksum())
                && Objects.equals(startup.startupMarketId(), disk.marketId())
                && Objects.equals(startup.startupVersion(), disk.version())) {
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

        public Path target() {
            return target;
        }

        public Path backup() {
            return backup;
        }

        /**
         * Post-commit cleanup after database commit succeeded. Cleanup failures are logged and
         * never thrown so a committed write is never reported as failed.
         */
        public void commitQuietly() {
            if (finalized) return;
            finalized = true;
            if (backup != null) {
                try {
                    deleteRecursively(backup);
                } catch (IOException e) {
                    log.warn("Committed plugin change for '{}' but could not delete backup directory '{}': {}",
                            target, backup, e.getMessage(), e);
                }
            }
        }

        /**
         * Rolls back the filesystem change after a downstream database failure.
         * Moves any newly installed target aside before restoring the backup; if rollback itself
         * fails, logs an error and throws an {@link IllegalStateException} naming the target and
         * backup location rather than swallowing the recovery failure.
         */
        public RuntimeException rollback(RuntimeException dbFailure) {
            if (finalized) {
                return dbFailure;
            }
            finalized = true;
            Path movedAside = null;
            try {
                if (Files.exists(target, LinkOption.NOFOLLOW_LINKS)) {
                    Path parent = target.getParent();
                    String targetName = target.getFileName().toString();
                    Path aside = parent.resolve(".market-rollback-" + targetName + "-" + UUID.randomUUID());
                    try {
                        moveDirectory(target, aside);
                        movedAside = aside;
                    } catch (IOException moveErr) {
                        deleteRecursively(target);
                    }
                }
                if (backup != null && Files.exists(backup, LinkOption.NOFOLLOW_LINKS)) {
                    moveDirectory(backup, target);
                }
            } catch (IOException rollbackErr) {
                String backupDesc = backup == null ? "none" : backup.toString();
                String message = "Database operation failed (" + dbFailure.getMessage()
                        + ") and filesystem rollback failed for '" + target
                        + "' (backup preserved at '" + backupDesc + "'): " + rollbackErr.getMessage();
                log.error(message, rollbackErr);
                IllegalStateException combined = new IllegalStateException(message, dbFailure);
                combined.addSuppressed(rollbackErr);
                return combined;
            } finally {
                if (movedAside != null) {
                    try {
                        deleteRecursively(movedAside);
                    } catch (IOException cleanupErr) {
                        log.warn("Rolled back plugin directory '{}' but could not remove temporary directory '{}': {}",
                                target, movedAside, cleanupErr.getMessage());
                    }
                }
            }
            return dbFailure;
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
        if (Files.isSymbolicLink(root)) {
            throw new IOException("Plugin root directory must not be a symbolic link: " + root);
        }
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
                } catch (IOException restoreErr) {
                    log.error("Failed to restore plugin directory '{}' from backup '{}': {}",
                            target, backup, restoreErr.getMessage(), restoreErr);
                    IOException enriched = new IOException(
                            "Failed to replace plugin directory '" + target
                                    + "' and failed to restore previous backup at '" + backup
                                    + "': " + restoreErr.getMessage(),
                            e);
                    enriched.addSuppressed(restoreErr);
                    throw enriched;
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

    public static void deleteRecursively(Path path) throws IOException {
        if (path == null || !Files.exists(path, LinkOption.NOFOLLOW_LINKS)) {
            return;
        }
        try (var walk = Files.walk(path)) {
            for (Path entry : walk.sorted(Comparator.reverseOrder()).toList()) {
                Files.deleteIfExists(entry);
            }
        }
    }

    public static void deleteRecursivelyQuietly(Path path) {
        try {
            deleteRecursively(path);
        } catch (IOException e) {
            log.warn("Best-effort cleanup failed for '{}': {}", path, e.getMessage());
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
        Path realDir = directory.toRealPath();
        for (var entry : files.entrySet()) {
            String rel = entry.getKey();
            if (!isValidRelativeFilePath(rel)) {
                throw new IllegalArgumentException("Invalid plugin file path: " + rel);
            }
            Path dest = realDir.resolve(rel).normalize();
            if (!dest.startsWith(realDir)) {
                throw new IllegalArgumentException("Plugin file escapes directory: " + rel);
            }
            Path parent = dest.getParent();
            if (parent != null) {
                Files.createDirectories(parent);
                if (!parent.toRealPath().startsWith(realDir)) {
                    throw new IllegalArgumentException("Plugin file parent escapes directory: " + rel);
                }
            }
            Files.write(dest, entry.getValue());
        }
        if (manifestJson != null && !manifestJson.isBlank()) {
            Files.writeString(realDir.resolve(MARKET_MANIFEST_NAME), manifestJson, StandardCharsets.UTF_8);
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
