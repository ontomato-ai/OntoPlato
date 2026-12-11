package io.ontomato.dataengine.controller;

import static com.alibaba.fastjson2.JSONObject.of;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.References;
import java.util.ArrayList;
import java.util.List;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

final class CoreAssetDeleteImpact {
    static final String PANEL = "platform:ProductPanel";
    static final String PROJECTION = "platform:ProductProjection";

    private CoreAssetDeleteImpact() {}

    record Selection(List<Call> calls) {
        List<String> ids(String type) {
            if (calls == null || calls.isEmpty()) throw invalidSelection();
            return calls.stream().map(call -> {
                var target = call == null ? null : call.target();
                if (target == null || !"object".equals(target.kind()) || !type.equals(target.objectType())
                        || target.primaryKey() == null || target.primaryKey().isBlank()) throw invalidSelection();
                return target.primaryKey();
            }).distinct().toList();
        }
    }

    record Call(Target target) {}
    record Target(String kind, String objectType, String primaryKey) {}

    static JSONObject object(String type, String id, String label) {
        return of("target", of("objectType", type, "primaryKey", id), "label", label);
    }

    static JSONObject impact(String summary, List<JSONObject> assets) {
        return of("summary", summary, "objects", assets, "total", assets.size());
    }

    static JSONObject referenced(String summary, List<JSONObject> assets, References references,
            CoreAssetProductReferences products, String lang) {
        var objects = new ArrayList<>(assets);
        references.panels().forEach(panel -> objects.add(object(PANEL, panel.id(), panel.label())));
        references.projections().forEach(projection -> objects.add(object(PROJECTION, projection.id(), projection.label())));
        return of("summary", summary + " " + products.guidance(references, lang), "objects", objects,
                "total", objects.size() + references.hiddenCount());
    }

    private static ResponseStatusException invalidSelection() {
        return new ResponseStatusException(HttpStatus.BAD_REQUEST, "Expected selected asset targets");
    }
}
