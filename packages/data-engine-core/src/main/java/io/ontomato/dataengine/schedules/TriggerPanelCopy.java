package io.ontomato.dataengine.schedules;

import com.fasterxml.jackson.databind.JsonNode;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.function.Function;

final class TriggerPanelCopy {
  private static final Set<String> LANGUAGES = Set.of("en", "zh-CN", "zh-TW", "ja", "fr", "de", "it", "ar");

  private TriggerPanelCopy() {}

  static String inputText(Function<String, String> text, String key) {
    return text.apply("platformSchedules.panelInput." + key);
  }

  static ScheduleException invalidInput(Function<String, String> text, String key) {
    return ScheduleJson.bad(inputText(text, key));
  }

  static String locale(Locale locale) {
    var tag = locale.toLanguageTag();
    if (LANGUAGES.contains(tag)) return tag;
    var language = locale.getLanguage();
    if ("zh".equals(language)) {
      var traditional = "Hant".equals(locale.getScript()) || Set.of("TW", "HK", "MO").contains(locale.getCountry());
      return traditional ? "zh-TW" : "zh-CN";
    }
    return LANGUAGES.contains(language) ? language : "en";
  }

  static Map<String, String> messages(String locale) {
    var copy = json("/schedule-run-lang/" + locale + ".json");
    var keys = new LinkedHashMap<String, String>();
    copy.fields().forEachRemaining(group -> group.getValue().fields().forEachRemaining(entry ->
        keys.put("platformSchedules." + group.getKey() + "." + entry.getKey(), entry.getValue().textValue())));
    return keys;
  }

  static Map<String, String> labels(String locale) {
    var messages = messages(locale);
    var labels = new LinkedHashMap<String, String>();
    messages.forEach((key, value) -> {
      if (key.startsWith("platformSchedules.panelManagement.") || key.equals("platformSchedules.action.runNow"))
        labels.put(key, value);
    });
    return labels;
  }

  static JsonNode json(String path) {
    try (var stream = TriggerPanelCopy.class.getResourceAsStream(path)) {
      return ScheduleJson.JSON.readTree(stream);
    } catch (IOException exception) {
      throw new UncheckedIOException(exception);
    }
  }
}
