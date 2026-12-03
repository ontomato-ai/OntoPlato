package io.ontomato.dataengine.logging;

import com.alibaba.fastjson2.JSON;
import com.alibaba.fastjson2.JSONObject;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.*;
import java.util.regex.Pattern;

/** The shared resource owns the grammar and budgets; this class only applies them. */
public final class ServiceLogFormat {
  public static final JSONObject DEFINITION = load();
  public static final JSONObject DEFAULTS = DEFINITION.getJSONObject("defaults");
  private static final JSONObject LIMITS = DEFINITION.getJSONObject("limits");
  private static final JSONObject REDACTION = DEFINITION.getJSONObject("redaction");
  private static final String REDACTION_REPLACEMENT = REDACTION.getString("replacement");
  private static final Set<String> REDACTED_FIELDS = Set.copyOf(REDACTION.getList("fields", String.class));
  private static final Set<String> CREDENTIAL_EXACT_KEYS = mergeLower(
    REDACTION.getList("credentialHeaders", String.class),
    REDACTION.getList("credentialKeys", String.class));
  private static final List<String> CREDENTIAL_KEY_SUFFIXES = REDACTION.getList("credentialKeySuffixes", String.class)
    .stream().map(s -> s.toLowerCase(Locale.ROOT)).toList();
  private static final Set<String> CREDENTIAL_QUERY_PARAMS = REDACTION.getList("credentialQueryParams", String.class)
    .stream().map(s -> s.toLowerCase(Locale.ROOT)).collect(java.util.stream.Collectors.toUnmodifiableSet());
  private static final Pattern CAMEL_BOUNDARY_1 = Pattern.compile("([a-z0-9])([A-Z])");
  private static final Pattern CAMEL_BOUNDARY_2 = Pattern.compile("([A-Z]+)([A-Z][a-z])");
  private static final Pattern TUPLE_SINGLE = Pattern.compile("(\\(\\s*b?')([A-Za-z0-9_.-]+)('\\s*,\\s*b?')(?:\\\\.|[^'\\\\\\r\\n])*('\\s*\\))");
  private static final Pattern TUPLE_DOUBLE = Pattern.compile("(\\(\\s*b?\")([A-Za-z0-9_.-]+)(\"\\s*,\\s*b?\")(?:\\\\.|[^\"\\\\\\r\\n])*(\"\\s*\\))");
  private static final Pattern QUOTED_KEY_DOUBLE_VAL = Pattern.compile("([\"'])([A-Za-z0-9_.-]+)\\1([ \\t]*:[ \\t]*)\"(?:\\\\.|[^\"\\\\\\r\\n])*\"");
  private static final Pattern QUOTED_KEY_SINGLE_VAL = Pattern.compile("([\"'])([A-Za-z0-9_.-]+)\\1([ \\t]*:[ \\t]*)'(?:\\\\.|[^'\\\\\\r\\n])*'");
  private static final Pattern UNQUOTED_KEY_DOUBLE_VAL = Pattern.compile("(^|[\\s,{\\[(\\r\\n])([A-Za-z0-9_.-]+)([ \\t]*[:=][ \\t]*)\"(?:\\\\.|[^\"\\\\\\r\\n])*\"(?:[ \\t]*,[ \\t]*\"(?:\\\\.|[^\"\\\\\\r\\n])*\")*");
  private static final Pattern UNQUOTED_KEY_SINGLE_VAL = Pattern.compile("(^|[\\s,{\\[(\\r\\n])([A-Za-z0-9_.-]+)([ \\t]*[:=][ \\t]*)'(?:\\\\.|[^'\\\\\\r\\n])*'(?:[ \\t]*,[ \\t]*'(?:\\\\.|[^'\\\\\\r\\n])*')*");
  private static final Pattern BRACKET_LIST_VAL = Pattern.compile("(^|[\\s,{\\[(\\r\\n])([\"']?)([A-Za-z0-9_.-]+)\\2([ \\t]*[:=][ \\t]*)\\[([^\\]\\r\\n]*)\\]");
  private static final Pattern URL_USERINFO = Pattern.compile("((?:https?|wss?|postgres(?:ql)?|jdbc:[a-z0-9]+|mysql|mariadb|mongodb(?:\\+srv)?|redis|amqp|bolt|clickhouse)://[^/\\s:@]+:)([^/\\s@]+)(@)", Pattern.CASE_INSENSITIVE);
  private static final Pattern QUERY_PARAM = Pattern.compile("([?&])([A-Za-z0-9_.-]+)=([^&\\s\"'\\]})#]+)");
  private static final Pattern HEADER_LINE = Pattern.compile("(^[ \\t]*|(?:>>|<<)[ \\t]*\"?)([A-Za-z0-9_.-]+)(:[ \\t]*)([^\\r\\n]+)", Pattern.MULTILINE);
  private static final Pattern COMMA_NEXT_FIELD = Pattern.compile(",[ \\t]*[A-Za-z0-9_.-]+[ \\t]*[:=]");
  private static final Pattern INLINE_HEADER = Pattern.compile("([\\s,{(\\[;])([A-Za-z0-9_.-]+)(:[ \\t]+)((?:(?:Bearer|Basic|Digest|Token)[ \\t]+)?[^\\s,;\\r\\n\"'\\[\\])}]+(?:;[ \\t]*[A-Za-z0-9_.-]+=[^\\s,;\\r\\n\"'\\[\\])}]+)*)");
  private static final Pattern INLINE_KV = Pattern.compile("(^|[\\s,{(\\[;&])([A-Za-z0-9_.-]+)(=)((?:(?:Bearer|Basic|Digest|Token)[ \\t]+)?[^\\s,;\\r\\n\"'\\[\\])}]+)");
  private static final Pattern STANDALONE_BEARER = Pattern.compile("\\b(Bearer)([ \\t]+)([A-Za-z0-9._~+/=-]{8,})");
  private static final Pattern STANDALONE_JWT = Pattern.compile("(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{8,}\\.[A-Za-z0-9_-]{8,}(?![A-Za-z0-9_-])");
  private static final DateTimeFormatter TIME = DateTimeFormatter.ofPattern("uuuu-MM-dd'T'HH:mm:ss.SSS'Z'").withZone(ZoneOffset.UTC);
  private static final Pattern LINE_PREFIX = Pattern.compile("^(\\S+) (\\S+) ");
  private ServiceLogFormat() {}
  private static Set<String> mergeLower(List<String> first, List<String> second) {
    Set<String> out = new LinkedHashSet<>();
    for (String item : first) out.add(item.toLowerCase(Locale.ROOT));
    for (String item : second) out.add(item.toLowerCase(Locale.ROOT));
    return Collections.unmodifiableSet(out);
  }
  private static String normalizeKey(String name) {
    String dashed = CAMEL_BOUNDARY_2.matcher(CAMEL_BOUNDARY_1.matcher(name).replaceAll("$1-$2")).replaceAll("$1-$2");
    return dashed.replace('_', '-').replace('.', '-').toLowerCase(Locale.ROOT);
  }
  public static boolean isSensitiveKey(String name) {
    if (name == null || name.isEmpty()) return false;
    String normalized = normalizeKey(name);
    if (CREDENTIAL_EXACT_KEYS.contains(normalized)) return true;
    for (String suffix : CREDENTIAL_KEY_SUFFIXES) {
      if (normalized.endsWith(suffix)) return true;
    }
    return false;
  }
  private static boolean isSensitiveQueryParam(String name) {
    return name != null && (CREDENTIAL_QUERY_PARAMS.contains(name.toLowerCase(Locale.ROOT)) || isSensitiveKey(name));
  }
  private static String replaceAll(String text, Pattern pattern, java.util.function.Function<java.util.regex.Matcher, String> replacer) {
    var matcher = pattern.matcher(text);
    if (!matcher.find()) return text;
    StringBuilder out = new StringBuilder(text.length());
    do {
      matcher.appendReplacement(out, java.util.regex.Matcher.quoteReplacement(replacer.apply(matcher)));
    } while (matcher.find());
    matcher.appendTail(out);
    return out.toString();
  }
  /** Redact credential headers, credential config keys, URL passwords, query tokens and standalone bearer tokens. */
  public static String redact(String value) {
    if (value == null || value.isEmpty()) return value;
    String text = replaceAll(value, TUPLE_SINGLE, m -> isSensitiveKey(m.group(2)) ? m.group(1) + m.group(2) + m.group(3) + REDACTION_REPLACEMENT + m.group(4) : m.group(0));
    text = replaceAll(text, TUPLE_DOUBLE, m -> isSensitiveKey(m.group(2)) ? m.group(1) + m.group(2) + m.group(3) + REDACTION_REPLACEMENT + m.group(4) : m.group(0));
    text = replaceAll(text, QUOTED_KEY_DOUBLE_VAL, m -> isSensitiveKey(m.group(2)) ? m.group(1) + m.group(2) + m.group(1) + m.group(3) + "\"" + REDACTION_REPLACEMENT + "\"" : m.group(0));
    text = replaceAll(text, QUOTED_KEY_SINGLE_VAL, m -> isSensitiveKey(m.group(2)) ? m.group(1) + m.group(2) + m.group(1) + m.group(3) + "'" + REDACTION_REPLACEMENT + "'" : m.group(0));
    text = replaceAll(text, UNQUOTED_KEY_DOUBLE_VAL, m -> isSensitiveKey(m.group(2)) ? m.group(1) + m.group(2) + m.group(3) + "\"" + REDACTION_REPLACEMENT + "\"" : m.group(0));
    text = replaceAll(text, UNQUOTED_KEY_SINGLE_VAL, m -> isSensitiveKey(m.group(2)) ? m.group(1) + m.group(2) + m.group(3) + "'" + REDACTION_REPLACEMENT + "'" : m.group(0));
    text = replaceAll(text, BRACKET_LIST_VAL, m -> {
      if (!isSensitiveKey(m.group(3))) return m.group(0);
      String inner = m.group(5).trim();
      String wrapped = inner.startsWith("\"") ? "\"" + REDACTION_REPLACEMENT + "\""
        : inner.startsWith("'") ? "'" + REDACTION_REPLACEMENT + "'" : REDACTION_REPLACEMENT;
      return m.group(1) + m.group(2) + m.group(3) + m.group(2) + m.group(4) + "[" + wrapped + "]";
    });
    text = replaceAll(text, URL_USERINFO, m -> m.group(1) + REDACTION_REPLACEMENT + m.group(3));
    text = replaceAll(text, QUERY_PARAM, m -> isSensitiveQueryParam(m.group(2)) ? m.group(1) + m.group(2) + "=" + REDACTION_REPLACEMENT : m.group(0));
    text = replaceAll(text, HEADER_LINE, m -> {
      if (!isSensitiveKey(m.group(2))) return m.group(0);
      String raw = m.group(4);
      String trimmed = raw.trim();
      if (trimmed.isEmpty() || trimmed.startsWith("\"") || trimmed.startsWith("'") || trimmed.startsWith("[")) return m.group(0);
      String suffix = "";
      if (m.group(1).endsWith("\"")) {
        if (raw.endsWith("[\\r][\\n]\"")) suffix = "[\\r][\\n]\"";
        else if (raw.endsWith("\"")) suffix = "\"";
      } else {
        var next = COMMA_NEXT_FIELD.matcher(raw);
        if (next.find()) suffix = raw.substring(next.start());
      }
      return m.group(1) + m.group(2) + m.group(3) + REDACTION_REPLACEMENT + suffix;
    });
    text = replaceAll(text, INLINE_HEADER, m -> isSensitiveKey(m.group(2)) ? m.group(1) + m.group(2) + m.group(3) + REDACTION_REPLACEMENT : m.group(0));
    text = replaceAll(text, INLINE_KV, m -> isSensitiveKey(m.group(2)) ? m.group(1) + m.group(2) + m.group(3) + REDACTION_REPLACEMENT : m.group(0));
    text = replaceAll(text, STANDALONE_BEARER, m -> m.group(1) + m.group(2) + REDACTION_REPLACEMENT);
    text = replaceAll(text, STANDALONE_JWT, m -> REDACTION_REPLACEMENT);
    return text;
  }
  private static JSONObject load() {
    try (InputStream in = ServiceLogFormat.class.getResourceAsStream("/service-logging-format.json")) {
      if (in == null) throw new IllegalStateException("Shared service logging contract is missing");
      return JSON.parseObject(new String(in.readAllBytes(), StandardCharsets.UTF_8));
    } catch (java.io.IOException error) { throw new ExceptionInInitializerError(error); }
  }
  public static List<String> fields(String key) { return DEFINITION.getList(key, String.class); }
  public static String time(long millis) { return TIME.format(Instant.ofEpochMilli(millis)); }
  public static int bytes(String value) { return value.getBytes(StandardCharsets.UTF_8).length; }
  public static String wellFormed(String value) {
    StringBuilder out = new StringBuilder(value.length());
    for (int i = 0; i < value.length(); i++) {
      char c = value.charAt(i);
      if (Character.isHighSurrogate(c) && i + 1 < value.length() && Character.isLowSurrogate(value.charAt(i + 1))) {
        out.append(c).append(value.charAt(++i));
      } else out.append(Character.isSurrogate(c) ? '\ufffd' : c);
    }
    return out.toString();
  }
  public static String quote(String value) {
    return JSON.toJSONString(wellFormed(value)).replace("\u2028", "\\u2028").replace("\u2029", "\\u2029");
  }
  public static String bound(String value, int limit) {
    String text = wellFormed(value);
    if (bytes(quote(text)) <= limit) return text;
    int available = limit - 2 - LIMITS.getIntValue("truncationMarkerReserveBytes");
    int headBudget = available / 2, tailBudget = available - headBudget;
    int head = 0, tail = text.length(), used = 0;
    while (head < text.length()) {
      int next = head + Character.charCount(text.codePointAt(head));
      int size = bytes(quote(text.substring(head, next))) - 2;
      if (used + size > headBudget) break;
      used += size; head = next;
    }
    used = 0;
    while (tail > head) {
      int next = tail - Character.charCount(text.codePointBefore(tail));
      int size = bytes(quote(text.substring(next, tail))) - 2;
      if (used + size > tailBudget) break;
      used += size; tail = next;
    }
    String marker = LIMITS.getString("truncationMarker").replace("{bytes}", String.valueOf(bytes(text.substring(head, tail))));
    return text.substring(0, head) + marker + text.substring(tail);
  }
  public static Map<String, Object> normalize(Map<String, ?> input) {
    Map<String, Object> event = new LinkedHashMap<>();
    List<String> invalid = new ArrayList<>();
    Set<String> fields = new LinkedHashSet<>(fields("prefixFields"));
    for (String group : List.of("baseFields", "httpFields", "downstreamFields", "errorFields")) fields.addAll(fields(group));
    for (String field : fields) {
      Object value = input.get(field);
      String choices = Map.of("service", "services", "kind", "kinds", "outcome", "outcomes").get(field);
      if (choices != null && !fields(choices).contains(String.valueOf(value))) value = null;
      if (value instanceof String text && !fields("prefixFields").contains(field) && !fields("tokenFields").contains(field)) {
        if (fields("identityFields").contains(field)) {
          if (bytes(quote(text)) > LIMITS.getIntValue("encodedIdentityBytes")) { value = null; invalid.add(field); }
          else value = wellFormed(text);
        } else {
          if (REDACTED_FIELDS.contains(field)) text = redact(text);
          Integer limit = LIMITS.getJSONObject("encodedFieldBytes").getInteger(field);
          value = bound(text, limit == null ? LIMITS.getIntValue("encodedTextBytes") : limit);
        }
      }
      event.put(field, value);
    }
    if (!invalid.isEmpty()) event.put("message", bound(event.get("message") + "; invalid log context: " + String.join(",", invalid), LIMITS.getJSONObject("encodedFieldBytes").getIntValue("message")));
    return event;
  }
  public static String line(Map<String, ?> event) {
    List<String> keys = new ArrayList<>(fields("baseFields"));
    if ("http".equals(event.get("kind"))) keys.addAll(fields("httpFields"));
    if ("downstream".equals(event.get("kind"))) keys.addAll(fields("downstreamFields"));
    if (fields("errorFields").stream().anyMatch(key -> event.get(key) != null)) keys.addAll(fields("errorFields"));
    List<String> parts = new ArrayList<>();
    for (String key : fields("prefixFields")) parts.add(String.valueOf(event.get(key)));
    for (String key : keys) {
      Object value = event.get(key);
      parts.add(key + "=" + (value == null ? DEFINITION.getString("missingValue")
        : fields("tokenFields").contains(key) || fields("integerFields").contains(key) ? value : quote(String.valueOf(value))));
    }
    return String.join(DEFINITION.getString("separator"), parts);
  }
  /** Restore one line written by {@link #line(Map)}; the shared definition owns fields, tokens and integer values. */
  public static Map<String, Object> parseLine(String line) {
    var prefix = LINE_PREFIX.matcher(line);
    if (!prefix.lookingAt() || !fields("levels").contains(prefix.group(2))) return null;
    Map<String, Object> values = new LinkedHashMap<>();
    values.put("time", prefix.group(1)); values.put("level", prefix.group(2));
    int end = prefix.end(), index = end;
    try {
      while (index < line.length()) {
        int keyStart = index;
        while (index < line.length() && (line.charAt(index) >= 'A' && line.charAt(index) <= 'Z'
            || line.charAt(index) >= 'a' && line.charAt(index) <= 'z')) index++;
        if (index == keyStart || index >= line.length() || line.charAt(index) != '=') break;
        String key = line.substring(keyStart, index++);
        int valueStart = index;
        if (index < line.length() && line.charAt(index) == '"') {
          index++;
          boolean closed = false;
          while (index < line.length()) {
            char current = line.charAt(index);
            if (current == '\\') {
              if (index + 1 >= line.length()) break;
              index += 2;
            } else if (current == '"') {
              index++;
              closed = true;
              break;
            } else index++;
          }
          if (!closed) break;
        } else {
          while (index < line.length() && line.charAt(index) != ' ') index++;
          if (index == valueStart) break;
        }
        String value = line.substring(valueStart, index);
        if (index < line.length()) {
          if (line.charAt(index) != ' ') break;
          index++;
        }
        values.put(key, value.equals(DEFINITION.getString("missingValue")) ? null
          : value.startsWith("\"") ? JSON.parse(value)
          : fields("integerFields").contains(key) ? Long.parseLong(value) : value);
        end = index;
      }
    } catch (RuntimeException invalid) { return null; }
    if (end != line.length() || !fields("services").contains(String.valueOf(values.get("service")))
        || !fields("kinds").contains(String.valueOf(values.get("kind"))) || !(values.get("message") instanceof String)) return null;
    return values;
  }
}
