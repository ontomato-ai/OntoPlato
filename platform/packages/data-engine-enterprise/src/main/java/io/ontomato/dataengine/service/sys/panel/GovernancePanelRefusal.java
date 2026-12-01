package io.ontomato.dataengine.service.sys.panel;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.service.OwnerRefusal;
import java.util.List;

/**
 * Governance owner refusal carrying optional per-field validation errors in the
 * {@code PanelFormError} shape expected by {@code ownerWriteFailure}.
 */
public final class GovernancePanelRefusal extends OwnerRefusal {
    private final List<ObjectNode> fieldErrors;

    public GovernancePanelRefusal(String code, String message) {
        this(code, message, List.of());
    }

    public GovernancePanelRefusal(String code, String message, List<ObjectNode> fieldErrors) {
        super(code, message);
        this.fieldErrors = fieldErrors == null ? List.of() : List.copyOf(fieldErrors);
    }

    public List<ObjectNode> fieldErrors() {
        return fieldErrors;
    }

    @Override
    public void writeTo(JSONObject envelope) {
        super.writeTo(envelope);
        if (!fieldErrors.isEmpty()) {
            JSONArray array = new JSONArray();
            for (ObjectNode error : fieldErrors) {
                array.add(JSONObject.parseObject(error.toString()));
            }
            envelope.put("errors", array);
        }
    }
}
