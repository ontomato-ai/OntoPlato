package io.ontomato.dataengine.episteme;

import com.alibaba.fastjson2.JSONObject;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

/** One-to-one content matching preserves evidence identity without confusing an insertion with an edit. */
public final class EpistemeLineage {
    private EpistemeLineage() {}
    public record Match(JSONObject before, JSONObject after, boolean unchanged) {}

    public static List<Match> match(List<JSONObject> before, List<JSONObject> after) {
        var used = new HashSet<String>();
        var matched = new HashSet<String>();
        var result = new ArrayList<Match>();
        for (var next : after) {
            var exact = before.stream().filter(old -> !used.contains(old.getString("id"))
                && java.util.Objects.equals(old.get("text"), next.get("text"))).findFirst();
            if (exact.isPresent()) {
                used.add(exact.get().getString("id")); matched.add(next.getString("id"));
                result.add(new Match(exact.get(), next, true));
            }
        }
        for (var next : after) {
            if (matched.contains(next.getString("id"))) continue;
            JSONObject best = null; double bestScore = 0.55;
            for (var old : before) {
                if (used.contains(old.getString("id"))) continue;
                double score = similarity(old.getString("text"), next.getString("text"));
                if (score > bestScore) { best = old; bestScore = score; }
            }
            if (best != null) { used.add(best.getString("id")); result.add(new Match(best, next, false)); }
        }
        return result;
    }

    private static double similarity(String left, String right) {
        var a = grams(left); var b = grams(right);
        if (a.isEmpty() || b.isEmpty()) return 0;
        var common = new HashSet<>(a); common.retainAll(b);
        return 2.0 * common.size() / (a.size() + b.size());
    }
    private static Set<String> grams(String value) {
        String normalized = value == null ? "" : value.replaceAll("\\s+", " ").trim();
        var result = new HashSet<String>();
        for (int i = 0; i + 1 < normalized.length(); i++) result.add(normalized.substring(i, i + 2));
        return result;
    }
}
