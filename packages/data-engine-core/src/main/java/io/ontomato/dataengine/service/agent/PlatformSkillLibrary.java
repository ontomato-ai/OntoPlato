package io.ontomato.dataengine.service.agent;

import java.io.IOException;
import java.nio.file.FileVisitResult;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.SimpleFileVisitor;
import java.nio.file.attribute.BasicFileAttributes;
import java.util.ArrayList;
import java.util.Base64;
import java.util.Comparator;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.stream.Collectors;
import java.util.stream.StreamSupport;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

/**
 * Reads built-in platform skill packages directly from the unified skills directory on disk without
 * mutating or injecting files at publish time.
 */
@Component
public class PlatformSkillLibrary {
  private static final Path CONTAINER_SKILLS_DIR = Path.of("/app/skills");
  private static final int MAX_ANCESTOR_LEVELS = 6;
  private static final int MAX_PACKAGE_BYTES = 20 * 1024 * 1024;

  private final Path explicitRoot;
  private final String configuredDir;

  @Autowired
  public PlatformSkillLibrary(@Value("${ONTOMATO_SKILLS_DIR:}") String configuredDir) {
    this.explicitRoot = null;
    this.configuredDir = configuredDir == null || configuredDir.isBlank() ? null : configuredDir.trim();
  }

  public PlatformSkillLibrary() {
    this((String) null);
  }

  public PlatformSkillLibrary(Path skillsRoot) {
    this.explicitRoot = Objects.requireNonNull(skillsRoot, "skillsRoot").toAbsolutePath().normalize();
    this.configuredDir = null;
  }

  /** Returns the unified platform provider skill identity for agent-runtime publication. */
  public static Map<String, Object> skillRef(String name) {
    return Map.of("namespace", Map.of("kind", "provider", "provider", "platform"), "name", name);
  }

  /**
   * Resolves the unified skills root directory in priority order:
   * 1) explicit constructor root (for tests),
   * 2) ONTOMATO_SKILLS_DIR property or environment variable,
   * 3) /app/skills inside container images,
   * 4) upward search from the current working directory for a directory containing skills/zh and skills/en.
   */
  public Path resolveSkillsRoot() {
    if (explicitRoot != null) {
      if (!Files.isDirectory(explicitRoot)) {
        throw new IllegalStateException("Configured platform skills directory does not exist: " + explicitRoot);
      }
      return explicitRoot;
    }

    String envDir = configuredDir != null ? configuredDir : System.getenv("ONTOMATO_SKILLS_DIR");
    if (envDir != null && !envDir.isBlank()) {
      Path resolved = Path.of(envDir.trim()).toAbsolutePath().normalize();
      if (!Files.isDirectory(resolved)) {
        throw new IllegalStateException("ONTOMATO_SKILLS_DIR does not point to a directory: " + resolved);
      }
      return resolved;
    }

    if (Files.isDirectory(CONTAINER_SKILLS_DIR)) {
      return CONTAINER_SKILLS_DIR;
    }

    Path current = Path.of("").toAbsolutePath().normalize();
    for (int depth = 0; current != null && depth <= MAX_ANCESTOR_LEVELS; depth++, current = current.getParent()) {
      Path candidate = current.resolve("skills");
      if (Files.isDirectory(candidate.resolve("zh")) && Files.isDirectory(candidate.resolve("en"))) {
        return candidate;
      }
    }

    throw new IllegalStateException(
        "Unable to locate platform skills directory (checked ONTOMATO_SKILLS_DIR, "
            + CONTAINER_SKILLS_DIR
            + ", and up to "
            + MAX_ANCESTOR_LEVELS
            + " ancestor levels from "
            + Path.of("").toAbsolutePath().normalize()
            + ")");
  }

  /**
   * Recursively reads all regular files under {@code <skillsRoot>/<locale>/<name>} as canonical
   * Base64-encoded raw bytes in stable lexicographic order, rejecting symbolic links, path
   * traversal outside the skill directory, and packages exceeding 20 MiB raw bytes.
   */
  public List<Map<String, String>> readSkillFiles(String name, String language) {
    validateSkillName(name);
    Path skillsRoot = resolveSkillsRoot();
    String preferredLocale = resolveLocale(language);

    Path localeDir = skillsRoot.resolve(preferredLocale).normalize();
    Path skillDir = localeDir.resolve(name).normalize();
    if ("zh".equals(preferredLocale) && !Files.isDirectory(skillDir)) {
      Path fallbackLocaleDir = skillsRoot.resolve("en").normalize();
      Path fallbackSkillDir = fallbackLocaleDir.resolve(name).normalize();
      if (Files.isDirectory(fallbackSkillDir)) {
        localeDir = fallbackLocaleDir;
        skillDir = fallbackSkillDir;
      }
    }

    if (!skillDir.startsWith(skillsRoot)) {
      throw new IllegalStateException("Platform skill path escapes skills root: " + skillDir);
    }
    if (Files.isSymbolicLink(localeDir) || Files.isSymbolicLink(skillDir)) {
      throw new IllegalStateException("Symbolic links are not allowed in platform skills directory: " + skillDir);
    }
    if (!Files.isDirectory(skillDir)) {
      throw new IllegalStateException("Missing platform skill directory: " + skillDir);
    }

    final Path realSkillsRoot;
    final Path realSkillDir;
    try {
      realSkillsRoot = skillsRoot.toRealPath();
      realSkillDir = skillDir.toRealPath();
    } catch (IOException e) {
      throw new IllegalStateException("Cannot resolve platform skill directory: " + skillDir, e);
    }
    if (!realSkillDir.startsWith(realSkillsRoot)) {
      throw new IllegalStateException("Platform skill directory resolves outside skills root: " + skillDir);
    }

    List<Map<String, String>> files = new ArrayList<>();
    long[] totalBytes = new long[] {0L};
    Path rootDir = skillDir;
    try {
      Files.walkFileTree(
          rootDir,
          new SimpleFileVisitor<>() {
            @Override
            public FileVisitResult preVisitDirectory(Path dir, BasicFileAttributes attrs)
                throws IOException {
              if (attrs.isSymbolicLink() || Files.isSymbolicLink(dir)) {
                throw new IllegalStateException(
                    "Symbolic links are not allowed in platform skill package: " + dir);
              }
              if (!dir.toRealPath().startsWith(realSkillDir)) {
                throw new IllegalStateException(
                    "Directory escapes platform skill package: " + dir);
              }
              return FileVisitResult.CONTINUE;
            }

            @Override
            public FileVisitResult visitFile(Path file, BasicFileAttributes attrs)
                throws IOException {
              if (attrs.isSymbolicLink() || Files.isSymbolicLink(file)) {
                throw new IllegalStateException(
                    "Symbolic links are not allowed in platform skill package: " + file);
              }
              if (!attrs.isRegularFile()) {
                return FileVisitResult.CONTINUE;
              }
              if (!file.toRealPath().startsWith(realSkillDir)) {
                throw new IllegalStateException("File escapes platform skill package: " + file);
              }
              Path relative = rootDir.relativize(file);
              String relativePath =
                  StreamSupport.stream(relative.spliterator(), false)
                      .map(Path::toString)
                      .collect(Collectors.joining("/"));
              byte[] raw = Files.readAllBytes(file);
              totalBytes[0] += raw.length;
              if (totalBytes[0] > MAX_PACKAGE_BYTES) {
                throw new IllegalStateException(
                    "Platform skill package exceeds maximum size of " + MAX_PACKAGE_BYTES + " bytes: " + rootDir);
              }
              String content = Base64.getEncoder().encodeToString(raw);
              files.add(Map.of("path", relativePath, "content", content));
              return FileVisitResult.CONTINUE;
            }
          });
    } catch (IOException e) {
      throw new IllegalStateException("Failed to read platform skill files from " + skillDir, e);
    }

    if (files.isEmpty()) {
      throw new IllegalStateException("Platform skill directory contains no files: " + skillDir);
    }

    files.sort(Comparator.comparing(file -> file.get("path")));
    return List.copyOf(files);
  }

  private static String resolveLocale(String language) {
    return language != null && language.toLowerCase(Locale.ROOT).startsWith("zh") ? "zh" : "en";
  }

  private static void validateSkillName(String name) {
    if (name == null
        || name.isBlank()
        || name.equals(".")
        || name.equals("..")
        || name.contains("/")
        || name.contains("\\")) {
      throw new IllegalArgumentException("Invalid platform skill name: " + name);
    }
  }
}
