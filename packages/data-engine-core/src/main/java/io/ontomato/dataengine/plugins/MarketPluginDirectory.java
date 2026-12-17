package io.ontomato.dataengine.plugins;

import com.fasterxml.jackson.annotation.JsonInclude;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.PlatformRefusalException;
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
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.UUID;
import java.util.regex.Pattern;
import lombok.extern.slf4j.Slf4j;
import org.springframework.http.HttpStatus;

/**
 * Shared filesystem, checksum, inspection, and two-column runtime-state helpers
 * for deployment-scoped Java plugin directories ({@code <root>/<pluginId>/ontoplato-market.json}).
 */
@Slf4j
public final class MarketPluginDirectory {
    public static final String MARKET_MANIFEST_NAME = "ontoplato-market.json";
    public static final long MAX_PACKAGE_BYTES = 512L * 1024L * 1024L;
    private static final Pattern IDENTITY_ID = Pattern.compile(IdentityPluginConfig.ID_PATTERN);
    private static final Pattern ADAPTER_DIR = Pattern.compile("[a-z0-9][a-z0-9._-]{0,62}");
    private static final Pattern MARKET_SLUG = Pattern.compile("[a-z0-9]+(?:[-_.][a-z0-9]+)*");
    private static final Pattern SHA256_CHECKSUM = Pattern.compile("sha256:[a-f0-9]{64}");
    private static final String SEMVER_NUM = "(?:0|[1-9]\\d*)";
    private static final String SEMVER_PART = "(?:\\*|[xX]|" + SEMVER_NUM + ")";
    private static final String SEMVER_TAIL =
            "(?:-(?:0|[1-9]\\d*|\\d*[a-zA-Z-][0-9a-zA-Z-]*)(?:\\.(?:0|[1-9]\\d*|\\d*[a-zA-Z-][0-9a-zA-Z-]*))*)?"
                    + "(?:\\+[0-9a-zA-Z-]+(?:\\.[0-9a-zA-Z-]+)*)?";
    private static final Pattern CANONICAL_SEMVER = Pattern.compile(
            SEMVER_NUM + "\\." + SEMVER_NUM + "\\." + SEMVER_NUM + SEMVER_TAIL);
    private static final Pattern SEMVER_PARTIAL = Pattern.compile(
            "v?" + SEMVER_PART + "(?:\\." + SEMVER_PART + "(?:\\." + SEMVER_PART + SEMVER_TAIL + ")?)?");
    private static final Pattern SEMVER_COMPARATOR = Pattern.compile("^(?:[<>]=?|[=~^])?" + SEMVER_PARTIAL.pattern() + "$");
    private static final Pattern SEMVER_OPERATOR_SPACE = Pattern.compile("([<>]=?|[=~^])\\s+");
    private static final ObjectMapper JSON = new ObjectMapper();
    private static final HexFormat HEX = HexFormat.of();

    private MarketPluginDirectory() {}

    public static final class PluginFailure extends RuntimeException {
        public final HttpStatus status;
        public final String code;
        public final List<PluginIssue> issues;

        public PluginFailure(HttpStatus status, String code, String message, List<PluginIssue> issues) {
            super(message);
            this.status = status;
            this.code = code;
            this.issues = issues == null ? List.of() : List.copyOf(issues);
        }

        public Map<String, Object> body() {
            Map<String, Object> out = new LinkedHashMap<>();
            out.put("code", code);
            out.put("message", getMessage());
            if (!issues.isEmpty()) out.put("issues", issues);
            return out;
        }
    }

    public record ManifestMetadata(String id, String version, String checksum, String title,
            String platformRange, String sourceLevel, List<String> provides) {
        /** Strict market-managed manifest predicate shared by listing, upgrade, and uninstall. */
        public boolean isValidMarketManifest(String expectedKind) {
            return isValidMarketId(id, expectedKind)
                    && isValidSemver(version)
                    && isValidSemverRange(platformRange)
                    && ("public".equals(sourceLevel) || "private".equals(sourceLevel))
                    && checksum != null && SHA256_CHECKSUM.matcher(checksum).matches();
        }
    }

    public record StartupSnapshot(String pluginId, boolean directoryPresentAtStartup, String runtimeStatus,
            String nativeStatus, String loadedMarketId, String loadedVersion, String loadedChecksum,
            String startupMarketId, String startupVersion, String startupChecksum, String jarName,
            String declaredApiVersion, int expectedApiVersion, String failureReason,
            List<String> capabilities, List<String> adapterTypes) {}

    public record DiskSnapshot(boolean exists, boolean readable, String checksum, String version, String marketId,
            String title, String platformRange, String sourceLevel, List<String> manifestProvides, String jarName,
            String declaredApiVersion, List<String> declaredApiVersions, boolean missingApiVersionHeader,
            int expectedApiVersion, List<String> declaredAdapterTypes,
            String problem, boolean incompatibleApiVersion, List<String> providerClasses) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PluginRuntimeStatus(String kind, String pluginId, String runtimeStatus, String nativeStatus,
            String loadedMarketId, String loadedVersion, String loadedChecksum, String jarName,
            String declaredApiVersion, int expectedApiVersion, String failureReason, List<String> capabilities,
            List<String> adapterTypes, @JsonInclude(JsonInclude.Include.ALWAYS) String pendingStatus,
            boolean diskPresent, String diskMarketId, String diskVersion, String diskChecksum,
            String diskDeclaredApiVersion, List<String> diskDeclaredApiVersions, Boolean diskMissingApiVersionHeader,
            String diskTitle, String diskPlatformRange,
            String diskSourceLevel, List<String> diskProvides, boolean restartRequired) {}

    @JsonInclude(JsonInclude.Include.NON_NULL)
    public record PluginIssue(String code, String message, String reference, String resolution,
            Map<String, String> params) {
        public PluginIssue(String code, String message, String reference, String resolution) {
            this(code, message, reference, resolution, null);
        }
    }

    public static boolean isValidIdentityPluginId(String id) {
        return id != null && IDENTITY_ID.matcher(id).matches();
    }

    public static boolean isValidDataAdapterDirName(String name) {
        return name != null && ADAPTER_DIR.matcher(name).matches() && !name.contains("..");
    }

    public static String marketKindFor(Contract contract) {
        if (contract == null) return null;
        return switch (contract.kind()) {
            case "identity", "identity-plugin" -> "identity-plugin";
            case "adapter", "data-adapter" -> "data-adapter";
            default -> contract.kind();
        };
    }

    public static boolean isValidMarketId(String id, String expectedKind) {
        if (id == null) return false;
        String[] parts = id.split(":", -1);
        if (parts.length != 3) return false;
        if (!MARKET_SLUG.matcher(parts[0]).matches() || !MARKET_SLUG.matcher(parts[2]).matches()) return false;
        return expectedKind != null ? expectedKind.equals(parts[1])
                : ("identity-plugin".equals(parts[1]) || "data-adapter".equals(parts[1]));
    }

    public static boolean isValidSemver(String value) {
        return value != null && CANONICAL_SEMVER.matcher(value).matches();
    }

    /** Validates node-semver range syntax (comparators, wildcards, hyphen ranges, and || unions). */
    public static boolean isValidSemverRange(String value) {
        if (value == null || value.isBlank()) return false;
        for (String branch : value.split("\\|\\|", -1)) {
            String trimmed = branch.trim();
            if (trimmed.isEmpty()) return false;
            if (trimmed.contains(" - ")) {
                String[] bounds = trimmed.split("\\s+-\\s+", -1);
                if (bounds.length != 2
                        || !SEMVER_PARTIAL.matcher(bounds[0].trim()).matches()
                        || !SEMVER_PARTIAL.matcher(bounds[1].trim()).matches()) {
                    return false;
                }
                continue;
            }
            String normalized = SEMVER_OPERATOR_SPACE.matcher(trimmed).replaceAll("$1");
            for (String token : normalized.split("\\s+")) {
                if (!SEMVER_COMPARATOR.matcher(token).matches()) return false;
            }
        }
        return true;
    }

    public static boolean isValidRelativeFilePath(String path) {
        if (path == null || path.isEmpty() || path.startsWith("/") || path.endsWith("/")
                || path.contains("\\") || MARKET_MANIFEST_NAME.equals(path)) {
            return false;
        }
        for (int i = 0; i < path.length(); i++) {
            if (Character.isISOControl(path.charAt(i))) return false;
        }
        for (String segment : path.split("/", -1)) {
            if (segment.isEmpty() || ".".equals(segment) || "..".equals(segment)) return false;
        }
        return true;
    }

    /** Resolves an immediate child directory under {@code root}, rejecting symlinks and path escapes. */
    public static Path resolvePluginChild(Path root, String dirName) {
        if (root == null) throw new IllegalArgumentException("Plugin root directory is required");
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
                if (!realRoot.equals(child.toRealPath().getParent())) {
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
        Path cursor = normalized;
        List<Path> tail = new ArrayList<>();
        while (cursor != null && Files.notExists(cursor, LinkOption.NOFOLLOW_LINKS)) {
            if (cursor.getFileName() != null) tail.add(cursor.getFileName());
            cursor = cursor.getParent();
        }
        if (cursor == null) return normalized;
        Path base;
        try {
            base = cursor.toRealPath();
        } catch (IOException e) {
            throw new UncheckedIOException("Cannot resolve ancestor of plugin root: " + root, e);
        }
        for (int i = tail.size() - 1; i >= 0; i--) base = base.resolve(tail.get(i));
        return base.normalize();
    }

    public static List<Path> listPluginSubdirectories(Path root) {
        if (root == null || Files.notExists(root, LinkOption.NOFOLLOW_LINKS)) return List.of();
        if (Files.isSymbolicLink(root)) {
            throw new UncheckedIOException(new IOException("Plugin root directory must not be a symbolic link: " + root));
        }
        if (!Files.isDirectory(root, LinkOption.NOFOLLOW_LINKS)) {
            throw new UncheckedIOException(new IOException("Plugin root is not a directory: " + root));
        }
        try (var entries = Files.list(root)) {
            return entries
                    .filter(path -> !path.getFileName().toString().startsWith("."))
                    .filter(path -> Files.isDirectory(path, LinkOption.NOFOLLOW_LINKS) || Files.isSymbolicLink(path))
                    .sorted(Comparator.comparing(path -> path.getFileName().toString()))
                    .toList();
        } catch (IOException e) {
            throw new UncheckedIOException("Cannot list plugin root " + root, e);
        }
    }

    /** Computes canonical market payload checksum over a directory (excluding {@code ontoplato-market.json}). */
    public static String computePayloadChecksum(Path directory) throws IOException {
        if (directory == null) return null;
        if (Files.isSymbolicLink(directory)) {
            throw new IOException("Symbolic link is not allowed as a plugin directory: " + directory);
        }
        if (!Files.isDirectory(directory, LinkOption.NOFOLLOW_LINKS)) return null;
        Path realDir = directory.toRealPath();
        record Entry(byte[] pathBytes, Path file) {}
        List<Entry> entries = new ArrayList<>();
        try (var walk = Files.walk(directory)) {
            for (Path path : walk.toList()) {
                String rel = directory.relativize(path).toString().replace('\\', '/');
                if (Files.isSymbolicLink(path)) throw new IOException("Symbolic link is not allowed in plugin directory: " + rel);
                if (!path.toRealPath().startsWith(realDir)) throw new IOException("Plugin entry escapes directory: " + rel);
                if (Files.isDirectory(path, LinkOption.NOFOLLOW_LINKS)) continue;
                if (!Files.isRegularFile(path, LinkOption.NOFOLLOW_LINKS)) {
                    throw new IOException("Unsupported special file in plugin directory: " + rel);
                }
                if (!MARKET_MANIFEST_NAME.equals(rel)) {
                    entries.add(new Entry(rel.getBytes(StandardCharsets.UTF_8), path));
                }
            }
        }
        entries.sort((left, right) -> Arrays.compareUnsigned(left.pathBytes(), right.pathBytes()));
        MessageDigest digest = sha256();
        ByteBuffer lengthBuf = ByteBuffer.allocate(8);
        for (Entry entry : entries) {
            updateLengthPrefixed(digest, lengthBuf, entry.pathBytes());
            updateLengthPrefixed(digest, lengthBuf, Files.readAllBytes(entry.file()));
        }
        return "sha256:" + HEX.formatHex(digest.digest());
    }

    /** Computes canonical market payload checksum over in-memory files (excluding {@code ontoplato-market.json}). */
    public static String computePayloadChecksum(Map<String, byte[]> files) {
        record Entry(byte[] pathBytes, byte[] content) {}
        List<Entry> entries = new ArrayList<>(files.size());
        for (var entry : files.entrySet()) {
            if (!MARKET_MANIFEST_NAME.equals(entry.getKey())) {
                entries.add(new Entry(entry.getKey().getBytes(StandardCharsets.UTF_8), entry.getValue()));
            }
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
        if (directory == null || Files.isSymbolicLink(directory)) return Optional.empty();
        Path manifestFile = directory.resolve(MARKET_MANIFEST_NAME);
        if (Files.isSymbolicLink(manifestFile) || !Files.isRegularFile(manifestFile, LinkOption.NOFOLLOW_LINKS)) {
            return Optional.empty();
        }
        try {
            JsonNode root = JSON.readTree(Files.readString(manifestFile, StandardCharsets.UTF_8));
            if (root == null || !root.isObject()) return Optional.empty();
            List<String> provides = new ArrayList<>();
            JsonNode providesNode = root.get("provides");
            if (providesNode != null && providesNode.isArray()) {
                for (JsonNode item : providesNode) {
                    if (item != null && item.isTextual() && !item.asText().isBlank()) provides.add(item.asText().trim());
                }
            }
            return Optional.of(new ManifestMetadata(
                    textOrNull(root, "id"), textOrNull(root, "version"), textOrNull(root, "checksum"),
                    textOrNull(root, "title"), textOrNull(root, "platformRange"), textOrNull(root, "sourceLevel"),
                    List.copyOf(provides)));
        } catch (IOException e) {
            return Optional.empty();
        }
    }

    public static Optional<ManifestMetadata> readMarketManifest(Path directory, String expectedKind) {
        return readManifestMetadata(directory).filter(meta -> meta.isValidMarketManifest(expectedKind));
    }

    public static DiskSnapshot inspectLiveDisk(Path directory, Contract contract) {
        if (directory == null) return missingDisk(contract.version());
        BasicFileAttributes attrs;
        try {
            attrs = Files.readAttributes(directory, BasicFileAttributes.class, LinkOption.NOFOLLOW_LINKS);
        } catch (NoSuchFileException missing) {
            return missingDisk(contract.version());
        } catch (IOException e) {
            return unreadableDisk(false, contract.version(), "Cannot inspect plugin directory: " + e.getMessage());
        }
        if (attrs.isSymbolicLink()) return unreadableDisk(true, contract.version(), "Symbolic link is not allowed as a plugin directory");
        if (!attrs.isDirectory()) return unreadableDisk(true, contract.version(), "Expected plugin directory but found non-directory entry");
        String checksum;
        try {
            checksum = computePayloadChecksum(directory);
        } catch (IOException e) {
            return unreadableDisk(true, contract.version(), "Cannot read plugin directory: " + e.getMessage());
        }
        ManifestMetadata manifest = readMarketManifest(directory, marketKindFor(contract)).orElse(null);
        DirectoryInspection inspection = ExternalJarLoader.inspectDirectoryReadOnly(directory, contract);
        String version = firstNonBlank(manifest == null ? null : manifest.version(), inspection.implementationVersion());
        return new DiskSnapshot(
                true, true, checksum, version,
                manifest == null ? null : manifest.id(), manifest == null ? null : manifest.title(),
                manifest == null ? null : manifest.platformRange(), manifest == null ? null : manifest.sourceLevel(),
                manifest == null ? List.of() : manifest.provides(),
                inspection.jarName(), inspection.declaredApiVersion(),
                inspection.declaredApiVersions(), inspection.missingApiVersionHeader(),
                inspection.expectedApiVersion(),
                inspection.declaredAdapterTypes(), inspection.problem(),
                inspection.incompatibleApiVersion(), inspection.providerClasses());
    }

    private static DiskSnapshot missingDisk(int expectedApiVersion) {
        return new DiskSnapshot(false, true, null, null, null, null, null, null, List.of(),
                null, null, List.of(), false, expectedApiVersion, List.of(), null, false, List.of());
    }

    private static DiskSnapshot unreadableDisk(boolean exists, int expectedApiVersion, String problem) {
        return new DiskSnapshot(exists, false, null, null, null, null, null, null, List.of(),
                null, null, List.of(), false, expectedApiVersion, List.of(), problem, false, List.of());
    }

    /** Compares startup-processed state against the live on-disk directory for two-column runtime reporting. */
    public static PluginRuntimeStatus buildRuntimeStatus(
            String kind, String pluginId, StartupSnapshot startup, DiskSnapshot disk, int expectedApiVersion) {
        String pendingStatus = resolvePendingStatus(startup, disk);
        boolean restartRequired = pendingStatus != null && !"active".equals(pendingStatus);
        boolean readableDisk = disk.exists() && disk.readable();
        List<String> diskProvides = readableDisk ? disk.manifestProvides() : null;
        String diskDeclaredApiVersion = readableDisk ? disk.declaredApiVersion() : null;
        List<String> diskDeclaredApiVersions = readableDisk ? disk.declaredApiVersions() : null;
        Boolean diskMissingApiVersionHeader = readableDisk && disk.missingApiVersionHeader() ? Boolean.TRUE : null;
        if (startup == null) {
            return new PluginRuntimeStatus(
                    kind, pluginId, !disk.readable() ? "unavailable" : "not_found",
                    !disk.readable() ? "UNAVAILABLE" : "NOT_FOUND", null, null, null,
                    disk.jarName(), disk.declaredApiVersion(), expectedApiVersion,
                    !disk.readable() ? disk.problem() : null,
                    "identity-plugin".equals(kind) ? List.of() : null,
                    "data-adapter".equals(kind) ? List.of() : null,
                    pendingStatus, disk.exists(), disk.marketId(), disk.version(), disk.checksum(),
                    diskDeclaredApiVersion, diskDeclaredApiVersions, diskMissingApiVersionHeader,
                    disk.title(), disk.platformRange(), disk.sourceLevel(),
                    diskProvides, restartRequired);
        }
        String failureReason = startup.failureReason() != null ? startup.failureReason() : (!disk.readable() ? disk.problem() : null);
        return new PluginRuntimeStatus(
                kind, pluginId, startup.runtimeStatus(), startup.nativeStatus(),
                startup.loadedMarketId(), startup.loadedVersion(), startup.loadedChecksum(),
                startup.jarName(), startup.declaredApiVersion(), startup.expectedApiVersion(), failureReason,
                startup.capabilities(), startup.adapterTypes(), pendingStatus, disk.exists(),
                disk.marketId(), disk.version(), disk.checksum(),
                diskDeclaredApiVersion, diskDeclaredApiVersions, diskMissingApiVersionHeader,
                disk.title(), disk.platformRange(), disk.sourceLevel(), diskProvides, restartRequired);
    }

    public static String resolvePendingStatus(StartupSnapshot startup, DiskSnapshot disk) {
        if (!disk.readable()) return null;
        if (startup == null || !startup.directoryPresentAtStartup()) return disk.exists() ? "pending_enable" : "active";
        if (!disk.exists()) return "pending_remove";
        if (startup.startupChecksum() != null && disk.checksum() != null
                && Objects.equals(startup.startupChecksum(), disk.checksum())
                && Objects.equals(startup.startupMarketId(), disk.marketId())
                && Objects.equals(startup.startupVersion(), disk.version())) {
            return "active";
        }
        return "pending_replace";
    }

    /** Validates uploaded file paths, size limit, and manifest payload checksum. */
    public static boolean validateUploadedFiles(
            String pluginId, String invalidCode, String expectedChecksum,
            Map<String, byte[]> files, List<PluginIssue> issues) {
        if (files == null || files.isEmpty()) {
            issues.add(new PluginIssue(invalidCode, "Plugin package contains no files.", pluginId, null));
            return false;
        }
        long totalBytes = 0L;
        for (var entry : files.entrySet()) {
            if (!isValidRelativeFilePath(entry.getKey())) {
                issues.add(new PluginIssue(invalidCode, "Invalid file path in plugin package: " + entry.getKey(),
                        entry.getKey(), null));
            }
            if (entry.getValue() != null) totalBytes += entry.getValue().length;
        }
        if (totalBytes > MAX_PACKAGE_BYTES) {
            issues.add(new PluginIssue("UPLOAD_TOO_LARGE",
                    "Plugin package exceeds the 512 MiB market package limit.", pluginId, null));
            return false;
        }
        if (!issues.isEmpty()) return false;
        if (!computePayloadChecksum(files).equals(expectedChecksum)) {
            issues.add(new PluginIssue("MARKET_PACKAGE_INVALID",
                    "Plugin payload checksum does not match manifest checksum.", pluginId, null));
            return false;
        }
        return true;
    }

    public static DirectoryInspection inspectUploadedFiles(String prefix, Contract contract, Map<String, byte[]> files) {
        Path temp = null;
        try {
            temp = Files.createTempDirectory(prefix);
            writeFilesInto(temp, files, null);
            return ExternalJarLoader.inspectDirectoryReadOnly(temp, contract);
        } catch (IOException e) {
            throw new UncheckedIOException("Cannot stage plugin for preflight inspection", e);
        } finally {
            deleteRecursivelyQuietly(temp);
        }
    }

    /**
     * Checks target slot occupancy on disk using {@code ontoplato-market.json} as the single source of truth.
     * Refuses overwriting manual unmanaged directories (directories without {@code ontoplato-market.json}).
     */
    public static Path checkInstallOrUpgradeSlot(
            Path root, String pluginId, String marketId, boolean replacing,
            String kind, String invalidCode, List<PluginIssue> issues) {
        Path targetDir;
        try {
            targetDir = resolvePluginChild(root, pluginId);
        } catch (IllegalArgumentException e) {
            issues.add(new PluginIssue(invalidCode, e.getMessage(), pluginId, null));
            return null;
        }
        boolean exists = Files.exists(targetDir, LinkOption.NOFOLLOW_LINKS);
        String existingMarketId = exists ? readMarketManifest(targetDir, kind).map(ManifestMetadata::id).orElse(null) : null;

        if (exists && existingMarketId == null) {
            issues.add(new PluginIssue("MARKET_SLOT_CONFLICT",
                    "Plugin directory '" + pluginId + "' already exists as a manually managed directory without a valid "
                            + MARKET_MANIFEST_NAME + "; refusing to overwrite it.",
                    pluginId, null, Map.of("kind", kind, "pluginId", pluginId, "reason", "unmanaged")));
            return targetDir;
        }
        if (replacing) {
            if (!exists) {
                issues.add(new PluginIssue("MARKET_UPGRADE_MISMATCH",
                        "Plugin directory '" + pluginId + "' is not installed and cannot be upgraded.", pluginId, null));
            } else if (!marketId.equals(existingMarketId)) {
                issues.add(new PluginIssue("MARKET_UPGRADE_MISMATCH",
                        "Plugin directory '" + pluginId + "' is managed by '" + existingMarketId
                                + "', not '" + marketId + "'.", pluginId, null));
            }
            return targetDir;
        }
        if (exists) {
            issues.add(marketId.equals(existingMarketId)
                    ? new PluginIssue("MARKET_ALREADY_INSTALLED",
                            "Plugin '" + pluginId + "' (" + marketId
                                    + ") is already installed in deployment scope; use upgrade instead.", pluginId, null)
                    : new PluginIssue("MARKET_SLOT_CONFLICT",
                            "Plugin directory '" + pluginId + "' is already managed by market package "
                                    + existingMarketId + ".",
                            pluginId, null,
                            Map.of("kind", kind, "pluginId", pluginId, "existingMarketId", existingMarketId, "reason", "occupied")));
        }
        for (Path sibling : listPluginSubdirectories(root)) {
            String siblingName = sibling.getFileName().toString();
            if (!pluginId.equals(siblingName)
                    && marketId.equals(readMarketManifest(sibling, kind).map(ManifestMetadata::id).orElse(null))) {
                issues.add(new PluginIssue("MARKET_ALREADY_INSTALLED",
                        "Market package " + marketId + " is already installed under directory '" + siblingName + "'.",
                        marketId, null));
                break;
            }
        }
        return targetDir;
    }

    /** Ensures an on-disk plugin directory exists, has a valid market manifest, and matches expectedMarketId if given. */
    public static DiskSnapshot requireManagedDirectoryForUninstall(
            Path root, String pluginId, String expectedMarketId, Contract contract) {
        String kind = marketKindFor(contract);
        if (Files.isSymbolicLink(root.resolve(pluginId))) {
            String msg = "Symbolic link is not a market-managed plugin directory: " + pluginId;
            throw new PluginFailure(HttpStatus.CONFLICT, "MARKET_SLOT_CONFLICT", msg, List.of(
                    new PluginIssue("MARKET_SLOT_CONFLICT", msg, pluginId, null,
                            Map.of("kind", kind, "pluginId", pluginId, "reason", "symlink"))));
        }
        Path targetDir;
        try {
            targetDir = resolvePluginChild(root, pluginId);
        } catch (IllegalArgumentException e) {
            throw new PlatformRefusalException(HttpStatus.BAD_REQUEST, "INVALID_REQUEST", e.getMessage());
        }
        DiskSnapshot disk = inspectLiveDisk(targetDir, contract);
        if (!disk.exists()) {
            throw new PlatformRefusalException(HttpStatus.NOT_FOUND, "MARKET_INSTANCE_NOT_FOUND",
                    "Plugin directory not found: " + pluginId);
        }
        if (disk.marketId() == null) {
            String msg = "Plugin directory '" + pluginId + "' is manually managed without a valid "
                    + MARKET_MANIFEST_NAME + " and cannot be uninstalled through the market.";
            throw new PluginFailure(HttpStatus.CONFLICT, "MARKET_SLOT_CONFLICT", msg, List.of(
                    new PluginIssue("MARKET_SLOT_CONFLICT", msg, pluginId, null,
                            Map.of("kind", kind, "pluginId", pluginId, "reason", "unmanaged"))));
        }
        if (expectedMarketId != null && !expectedMarketId.isBlank()
                && !expectedMarketId.trim().equals(disk.marketId())) {
            String expected = expectedMarketId.trim();
            String msg = "Plugin directory '" + pluginId + "' is managed by '" + disk.marketId()
                    + "', not '" + expected + "'.";
            throw new PluginFailure(HttpStatus.CONFLICT, "MARKET_SLOT_CONFLICT", msg, List.of(
                    new PluginIssue("MARKET_SLOT_CONFLICT", msg, pluginId, null,
                            Map.of("kind", kind, "pluginId", pluginId,
                                    "existingMarketId", disk.marketId(), "expectedMarketId", expected, "reason", "mismatch"))));
        }
        return disk;
    }

    /** Stages plugin files + {@code ontoplato-market.json} in a hidden sibling and swaps into {@code root/<dirName>/}. */
    public static void replaceDirectory(Path root, String dirName, Map<String, byte[]> files, String manifestJson)
            throws IOException {
        if (Files.isSymbolicLink(root)) throw new IOException("Plugin root directory must not be a symbolic link: " + root);
        Files.createDirectories(root);
        Path target = resolvePluginChild(root, dirName);
        String token = UUID.randomUUID().toString();
        Path stage = resolvePluginChild(root, ".market-stage-" + dirName + "-" + token);
        Path backup = resolvePluginChild(root, ".market-backup-" + dirName + "-" + token);
        boolean movedOld = false;
        try {
            Files.createDirectories(stage);
            writeFilesInto(stage, files, manifestJson);
            if (Files.exists(target, LinkOption.NOFOLLOW_LINKS)) {
                moveDirectory(target, backup);
                movedOld = true;
            }
            moveDirectory(stage, target);
            if (movedOld) deleteRecursivelyQuietly(backup);
        } catch (IOException | RuntimeException e) {
            deleteRecursivelyQuietly(stage);
            if (movedOld && !Files.exists(target, LinkOption.NOFOLLOW_LINKS)
                    && Files.exists(backup, LinkOption.NOFOLLOW_LINKS)) {
                try {
                    moveDirectory(backup, target);
                } catch (IOException restoreErr) {
                    log.error("Failed to restore plugin directory '{}' from '{}': {}", target, backup, restoreErr.getMessage(), restoreErr);
                    e.addSuppressed(restoreErr);
                }
            }
            throw e;
        }
    }

    /** Moves {@code root/<dirName>/} aside into a hidden sibling and deletes it recursively. */
    public static void removeDirectory(Path root, String dirName) throws IOException {
        Path target = resolvePluginChild(root, dirName);
        if (!Files.exists(target, LinkOption.NOFOLLOW_LINKS)) return;
        Path staged = resolvePluginChild(root, ".market-remove-" + dirName + "-" + UUID.randomUUID());
        moveDirectory(target, staged);
        deleteRecursivelyQuietly(staged);
    }

    public static void deleteRecursively(Path path) throws IOException {
        if (path == null || !Files.exists(path, LinkOption.NOFOLLOW_LINKS)) return;
        try (var walk = Files.walk(path)) {
            for (Path entry : walk.sorted(Comparator.reverseOrder()).toList()) Files.deleteIfExists(entry);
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
            if (value != null && !value.isBlank()) return value.trim();
        }
        return null;
    }

    private static void writeFilesInto(Path directory, Map<String, byte[]> files, String manifestJson) throws IOException {
        Path realDir = directory.toRealPath();
        for (var entry : files.entrySet()) {
            String rel = entry.getKey();
            if (!isValidRelativeFilePath(rel)) throw new IllegalArgumentException("Invalid plugin file path: " + rel);
            Path dest = realDir.resolve(rel).normalize();
            if (!dest.startsWith(realDir)) throw new IllegalArgumentException("Plugin file escapes directory: " + rel);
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
        if (value == null || !value.isTextual()) return null;
        String trimmed = value.asText().trim();
        return trimmed.isEmpty() ? null : trimmed;
    }
}
