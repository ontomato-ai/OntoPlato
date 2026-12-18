package io.ontomato.dataengine.service;

import jakarta.servlet.http.HttpServletRequest;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.net.URLDecoder;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.function.Function;
import java.util.regex.Matcher;
import java.util.regex.Pattern;
import org.springframework.web.multipart.MultipartFile;
import org.springframework.web.multipart.MultipartHttpServletRequest;

/**
 * Bounded streaming RFC 7578 {@code multipart/form-data} parser dedicated to Action execution and
 * trial endpoints. Streams uploaded file parts directly to per-request temporary files on disk,
 * enforcing actual raw byte limits without relying on {@code Content-Length} or changing global
 * Spring/Tomcat multipart settings for unrelated endpoints.
 */
public final class ActionMultipartParser {
  private static final int BUFFER_SIZE = 64 * 1024;
  private static final int MAX_PREAMBLE_BYTES = 4 * 1024;
  private static final int MAX_HEADER_BYTES = 16 * 1024;
  private static final long MAX_FORM_FIELDS_BYTES = 64L * 1024L * 1024L;
  private static final int MAX_FILE_PARTS = 64;

  private static final Pattern BOUNDARY_PATTERN =
      Pattern.compile(";\\s*boundary=(?:\"([^\"]+)\"|([^\\s;]+))", Pattern.CASE_INSENSITIVE);
  private static final Pattern NAME_PATTERN =
      Pattern.compile(";\\s*name=(?:\"((?:\\\\.|[^\"\\\\])*)\"|([^\\s;]+))", Pattern.CASE_INSENSITIVE);
  private static final Pattern FILENAME_EXT_PATTERN =
      Pattern.compile(";\\s*filename\\*=UTF-8''([^\\s;]+)", Pattern.CASE_INSENSITIVE);
  private static final Pattern FILENAME_PATTERN =
      Pattern.compile(";\\s*filename=(?:\"((?:\\\\.|[^\"\\\\])*)\"|([^\\s;]+))", Pattern.CASE_INSENSITIVE);

  private ActionMultipartParser() {}

  public record ParsedRequest(
      Map<String, String> fields,
      List<ActionExecutionFiles.InputFile> files,
      List<Path> tempFiles) implements AutoCloseable {
    public String field(String name) {
      return fields.get(name);
    }

    @Override
    public void close() {
      for (Path path : tempFiles) {
        try {
          Files.deleteIfExists(path);
        } catch (IOException ignored) {
          // Best-effort per-request temp cleanup.
        }
      }
    }
  }

  public interface SizeMessages {
    String singleTooLarge(int maxFileMiB);

    String totalTooLarge(int maxTotalMiB);
  }

  public static ParsedRequest parse(
      HttpServletRequest request,
      ActionFileLimits limits,
      String errorCode,
      SizeMessages messages) throws IOException {
    if (request instanceof MultipartHttpServletRequest multipart) {
      return fromMultipartRequest(multipart);
    }
    String contentType = request.getContentType();
    if (contentType == null || !contentType.toLowerCase(Locale.ROOT).startsWith("multipart/form-data")) {
      Map<String, String> fields = new LinkedHashMap<>();
      for (var entry : request.getParameterMap().entrySet()) {
        if (entry.getValue() != null && entry.getValue().length > 0) {
          fields.put(entry.getKey(), entry.getValue()[0]);
        }
      }
      return new ParsedRequest(fields, List.of(), List.of());
    }
    return parseStream(request.getInputStream(), contentType, limits, errorCode, messages);
  }

  private static ParsedRequest fromMultipartRequest(MultipartHttpServletRequest multipart) {
    Map<String, String> fields = new LinkedHashMap<>();
    for (var entry : multipart.getParameterMap().entrySet()) {
      if (entry.getValue() != null && entry.getValue().length > 0) {
        fields.put(entry.getKey(), entry.getValue()[0]);
      }
    }
    List<MultipartFile> rawFiles = multipart.getFiles("file");
    List<ActionExecutionFiles.InputFile> files = new ArrayList<>(rawFiles.size());
    for (MultipartFile part : rawFiles) {
      files.add(ActionExecutionFiles.InputFile.fromMultipart(part));
    }
    return new ParsedRequest(fields, List.copyOf(files), List.of());
  }

  public static ParsedRequest parseStream(
      InputStream input,
      String contentType,
      ActionFileLimits limits,
      String errorCode,
      SizeMessages messages) throws IOException {
    String boundary = extractBoundary(contentType, errorCode);
    byte[] firstDelimiter = ("--" + boundary).getBytes(StandardCharsets.ISO_8859_1);
    byte[] nextDelimiter = ("\r\n--" + boundary).getBytes(StandardCharsets.ISO_8859_1);
    byte[] headerEnd = "\r\n\r\n".getBytes(StandardCharsets.ISO_8859_1);

    Map<String, String> fields = new LinkedHashMap<>();
    List<ActionExecutionFiles.InputFile> files = new ArrayList<>();
    List<Path> tempFiles = new ArrayList<>();

    byte[] readBuf = new byte[BUFFER_SIZE];
    byte[] buf = new byte[0];
    int len = 0;

    enum State { PREAMBLE, AFTER_BOUNDARY, HEADERS, BODY, DONE }
    State state = State.PREAMBLE;

    PartMeta currentPart = null;
    ByteArrayOutputStream fieldSink = null;
    OutputStream fileSink = null;
    Path currentTempFile = null;
    long currentFileBytes = 0L;
    long totalFileBytes = 0L;
    long totalFieldBytes = 0L;

    try {
      int n;
      while ((n = input.read(readBuf)) != -1) {
        if (state == State.DONE) {
          continue;
        }
        if (n == 0) {
          continue;
        }
        if (buf.length - len < n) {
          int nextCap = Math.max(len + n, Math.max(BUFFER_SIZE, buf.length * 2));
          buf = Arrays.copyOf(buf, nextCap);
        }
        System.arraycopy(readBuf, 0, buf, len, n);
        len += n;

        boolean progressed = true;
        while (progressed && state != State.DONE) {
          progressed = false;

          if (state == State.PREAMBLE) {
            int idx = indexOf(buf, len, firstDelimiter);
            if (idx < 0) {
              if (len > MAX_PREAMBLE_BYTES + firstDelimiter.length) {
                throw new OwnerRefusal(errorCode, "Malformed multipart request preamble");
              }
              break;
            }
            len = consumePrefix(buf, len, idx + firstDelimiter.length);
            state = State.AFTER_BOUNDARY;
            progressed = true;
            continue;
          }

          if (state == State.AFTER_BOUNDARY) {
            if (len < 2) {
              break;
            }
            if (buf[0] == '-' && buf[1] == '-') {
              len = 0;
              state = State.DONE;
              progressed = true;
              continue;
            }
            if (buf[0] == '\r' && buf[1] == '\n') {
              len = consumePrefix(buf, len, 2);
              state = State.HEADERS;
              progressed = true;
              continue;
            }
            throw new OwnerRefusal(errorCode, "Malformed multipart boundary suffix");
          }

          if (state == State.HEADERS) {
            int idx = indexOf(buf, len, headerEnd);
            if (idx < 0) {
              if (len > MAX_HEADER_BYTES) {
                throw new OwnerRefusal(errorCode, "Multipart part headers exceed limit");
              }
              break;
            }
            String headerText = new String(buf, 0, idx, StandardCharsets.UTF_8);
            len = consumePrefix(buf, len, idx + headerEnd.length);
            currentPart = parseHeaders(headerText, errorCode);
            if ("file".equals(currentPart.name()) || currentPart.filename() != null) {
              if (!"file".equals(currentPart.name())) {
                // Unexpected file field: skip safely with bounded check.
                fileSink = OutputStream.nullOutputStream();
                currentTempFile = null;
              } else {
                if (files.size() >= MAX_FILE_PARTS) {
                  throw new OwnerRefusal(errorCode, "Too many uploaded file parts");
                }
                currentTempFile = Files.createTempFile("ontomato-action-upload-", ".part");
                tempFiles.add(currentTempFile);
                fileSink = Files.newOutputStream(currentTempFile);
              }
              currentFileBytes = 0L;
              fieldSink = null;
            } else {
              fieldSink = new ByteArrayOutputStream();
              fileSink = null;
              currentTempFile = null;
            }
            state = State.BODY;
            progressed = true;
            continue;
          }

          if (state == State.BODY) {
            int idx = indexOf(buf, len, nextDelimiter);
            if (idx >= 0) {
              if (idx > 0) {
                if (fileSink != null) {
                  currentFileBytes += idx;
                  if (currentTempFile != null) {
                    totalFileBytes += idx;
                    if (currentFileBytes > limits.maxFileBytes()) {
                      throw new OwnerRefusal(errorCode, messages.singleTooLarge(limits.maxFileMiB()));
                    }
                    if (totalFileBytes > limits.maxTotalBytes()) {
                      throw new OwnerRefusal(errorCode, messages.totalTooLarge(limits.maxTotalMiB()));
                    }
                  }
                  fileSink.write(buf, 0, idx);
                } else if (fieldSink != null) {
                  totalFieldBytes += idx;
                  if (totalFieldBytes > MAX_FORM_FIELDS_BYTES) {
                    throw new OwnerRefusal(errorCode, "Form fields exceed size limit");
                  }
                  fieldSink.write(buf, 0, idx);
                }
              }
              if (fileSink != null) {
                fileSink.close();
                fileSink = null;
                if (currentTempFile != null) {
                  files.add(ActionExecutionFiles.InputFile.fromTempFile(
                      currentPart.filename(), currentPart.contentType(), currentFileBytes, currentTempFile));
                  currentTempFile = null;
                }
              } else if (fieldSink != null) {
                fields.put(currentPart.name(), fieldSink.toString(StandardCharsets.UTF_8));
                fieldSink = null;
              }
              currentPart = null;
              len = consumePrefix(buf, len, idx + nextDelimiter.length);
              state = State.AFTER_BOUNDARY;
              progressed = true;
              continue;
            }

            int keep = nextDelimiter.length - 1;
            if (len > keep) {
              int flush = len - keep;
              if (fileSink != null) {
                currentFileBytes += flush;
                if (currentTempFile != null) {
                  totalFileBytes += flush;
                  if (currentFileBytes > limits.maxFileBytes()) {
                    throw new OwnerRefusal(errorCode, messages.singleTooLarge(limits.maxFileMiB()));
                  }
                  if (totalFileBytes > limits.maxTotalBytes()) {
                    throw new OwnerRefusal(errorCode, messages.totalTooLarge(limits.maxTotalMiB()));
                  }
                }
                fileSink.write(buf, 0, flush);
              } else if (fieldSink != null) {
                totalFieldBytes += flush;
                if (totalFieldBytes > MAX_FORM_FIELDS_BYTES) {
                  throw new OwnerRefusal(errorCode, "Form fields exceed size limit");
                }
                fieldSink.write(buf, 0, flush);
              }
              len = consumePrefix(buf, len, flush);
            }
            break;
          }
        }
      }

      if (state != State.DONE) {
        throw new OwnerRefusal(errorCode, "Multipart upload ended before closing boundary");
      }
      return new ParsedRequest(fields, List.copyOf(files), tempFiles);
    } catch (RuntimeException | IOException error) {
      if (fileSink != null) {
        try {
          fileSink.close();
        } catch (IOException ignored) {
          // Best effort before deleting temp files.
        }
      }
      for (Path path : tempFiles) {
        try {
          Files.deleteIfExists(path);
        } catch (IOException ignored) {
          // Best effort cleanup on failure.
        }
      }
      throw error;
    }
  }

  private record PartMeta(String name, String filename, String contentType) {}

  private static String extractBoundary(String contentType, String errorCode) {
    Matcher matcher = BOUNDARY_PATTERN.matcher(contentType);
    if (!matcher.find()) {
      throw new OwnerRefusal(errorCode, "Missing multipart boundary");
    }
    String boundary = matcher.group(1) != null ? matcher.group(1) : matcher.group(2);
    if (boundary == null || boundary.isBlank() || boundary.length() > 200) {
      throw new OwnerRefusal(errorCode, "Invalid multipart boundary");
    }
    return boundary.trim();
  }

  private static PartMeta parseHeaders(String headerText, String errorCode) {
    String disposition = null;
    String contentType = null;
    for (String line : headerText.split("\r\n")) {
      int colon = line.indexOf(':');
      if (colon <= 0) continue;
      String key = line.substring(0, colon).trim().toLowerCase(Locale.ROOT);
      String value = line.substring(colon + 1).trim();
      if ("content-disposition".equals(key)) disposition = value;
      else if ("content-type".equals(key)) contentType = value;
    }
    if (disposition == null || !disposition.toLowerCase(Locale.ROOT).startsWith("form-data")) {
      throw new OwnerRefusal(errorCode, "Multipart part missing form-data Content-Disposition");
    }
    Matcher nameMatcher = NAME_PATTERN.matcher(disposition);
    if (!nameMatcher.find()) {
      throw new OwnerRefusal(errorCode, "Multipart part missing field name");
    }
    String name = nameMatcher.group(1) != null ? unescape(nameMatcher.group(1)) : nameMatcher.group(2);
    String filename = null;
    Matcher extMatcher = FILENAME_EXT_PATTERN.matcher(disposition);
    if (extMatcher.find()) {
      filename = URLDecoder.decode(extMatcher.group(1), StandardCharsets.UTF_8);
    } else {
      Matcher fnMatcher = FILENAME_PATTERN.matcher(disposition);
      if (fnMatcher.find()) {
        filename = fnMatcher.group(1) != null ? unescape(fnMatcher.group(1)) : fnMatcher.group(2);
      }
    }
    return new PartMeta(name, filename, contentType);
  }

  private static String unescape(String value) {
    StringBuilder out = new StringBuilder(value.length());
    for (int i = 0; i < value.length(); i++) {
      char c = value.charAt(i);
      if (c == '\\' && i + 1 < value.length()) {
        out.append(value.charAt(++i));
      } else {
        out.append(c);
      }
    }
    return out.toString();
  }

  private static int indexOf(byte[] haystack, int haystackLen, byte[] needle) {
    if (needle.length == 0 || haystackLen < needle.length) return -1;
    byte first = needle[0];
    int max = haystackLen - needle.length;
    outer:
    for (int i = 0; i <= max; i++) {
      if (haystack[i] != first) continue;
      for (int j = 1; j < needle.length; j++) {
        if (haystack[i + j] != needle[j]) continue outer;
      }
      return i;
    }
    return -1;
  }

  private static int consumePrefix(byte[] buf, int len, int consumed) {
    int remaining = len - consumed;
    if (remaining > 0) {
      System.arraycopy(buf, consumed, buf, 0, remaining);
    }
    return remaining;
  }

  public static SizeMessages localizedMessages(Function<String, String> langLookup) {
    return new SizeMessages() {
      @Override
      public String singleTooLarge(int maxFileMiB) {
        return formatMessage(
            langLookup.apply("Action.fileTooLarge"),
            "Uploaded file exceeds the {0} MB limit",
            maxFileMiB);
      }

      @Override
      public String totalTooLarge(int maxTotalMiB) {
        return formatMessage(
            langLookup.apply("Action.filesTotalTooLarge"),
            "Total uploaded file size exceeds the {0} MB limit",
            maxTotalMiB);
      }
    };
  }

  static String formatMessage(String template, String fallback, int mib) {
    String base = (template == null || template.isBlank() || template.startsWith("Action."))
        ? fallback
        : template;
    return base.replace("{0}", String.valueOf(mib));
  }
}
