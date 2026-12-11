package io.ontomato.dataengine.service.sys.panel;

import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.applyDraftOrSubmitted;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.describe;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.field;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.nonBlank;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.option;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.recordQuery;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.selectControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.stringList;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.textControl;
import static io.ontomato.dataengine.service.sys.panel.GovernancePanelFormHelper.textField;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.service.PanelFormFields;
import io.ontomato.dataengine.service.sys.bean.PermissionAttributeSource;
import io.ontomato.dataengine.service.sys.impl.PermissionAttributeSources;
import io.ontomato.dataengine.service.sys.impl.PermissionAttributeSources.SourceClass;
import io.ontomato.dataengine.service.sys.impl.PermissionAttributeSources.SourceField;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import lombok.RequiredArgsConstructor;
import org.springframework.stereotype.Service;

/**
 * Panel owner for {@code platform:PermissionAttribute}: the derived user attributes of a domain, keyed by attribute
 * name. Every rule and choice comes from {@link PermissionAttributeSources}, which the attribute API and the
 * permission skill use as well; this class only shapes them for the panel.
 */
@Service
@RequiredArgsConstructor
public class PermissionAttributeGovernancePanelSvc {
    public static final String TYPE = "platform:PermissionAttribute";
    private static final String SAVE_PATH = "/panel/governance/permission-attributes/save";
    private static final List<String> FIELDS = List.of("attrName", "className", "matchField", "accountField", "match", "valueField");

    private final PermissionAttributeSources sources;

    public JSONObject query(String domainId, String search, int pageNumber, int pageSize, GovernancePanelCopy copy) {
        String needle = search == null ? "" : search.trim().toLowerCase(Locale.ROOT);
        List<PermissionAttributeSource> matching = sources.list(domainId).stream()
                .filter(source -> source.attrName().toLowerCase(Locale.ROOT).contains(needle)).toList();
        Map<String, SourceClass> classes = sources.sourceClasses(domainId);
        JSONArray rows = new JSONArray();
        matching.stream().skip((long) (pageNumber - 1) * pageSize).limit(pageSize)
                .forEach(source -> rows.add(toRecord(source, classes, copy)));
        return recordQuery(rows, matching.size());
    }

    public JSONObject record(String domainId, String attrName, GovernancePanelCopy copy) {
        return toRecord(sources.get(attrName, domainId, copy), sources.sourceClasses(domainId), copy);
    }

    /** Whether the viewer may define derived attributes: the reason they may not, or null. */
    public String defineRefusal(String domainId, String actorId, GovernancePanelCopy copy) {
        return sources.definerRefusal(actorId, domainId, copy);
    }

    public JSONObject form(String domainId, String actorId, String attrName, JSONObject draft, GovernancePanelCopy copy) {
        return describeForm(domainId, actorId, values(sources.get(attrName, domainId, copy)), false, draft, copy);
    }

    public JSONObject createForm(String domainId, String actorId, JSONObject draft, GovernancePanelCopy copy) {
        return describeForm(domainId, actorId, createDefaults(), true, draft, copy);
    }

    /** What a new attribute starts from, in the form and in its save: a save carries only the fields the user touched. */
    private static JSONObject createDefaults() {
        return JSONObject.of("accountField", "loginCode", "match", PermissionAttributeSources.EXACT);
    }

    /** Saves the form values; an existing attribute keeps its name, which is its primary key. */
    public JSONObject save(String domainId, String actorId, JSONObject request, GovernancePanelCopy copy) {
        String id = nonBlank(request.getString("id"));
        JSONObject saved = id == null ? createDefaults() : values(sources.get(id, domainId, copy));
        JSONObject values = applyDraftOrSubmitted(saved, request, stringList(request.get("submittedFields")));
        if (id != null) values.put("attrName", id);
        sources.save(source(values), id == null, domainId, actorId, copy);
        String attrName = sources.get(values.getString("attrName"), domainId, copy).attrName();
        return JSONObject.of("id", attrName, "record", record(domainId, attrName, copy));
    }

    public JSONObject delete(String domainId, String actorId, String attrName, GovernancePanelCopy copy) {
        String name = sources.get(attrName, domainId, copy).attrName();
        sources.delete(name, domainId, actorId, copy);
        return JSONObject.of("id", name, "deleted", true);
    }

    private JSONObject describeForm(String domainId, String actorId, JSONObject saved, boolean creating, JSONObject draft,
            GovernancePanelCopy copy) {
        JSONObject values = applyDraftOrSubmitted(saved, draft, null);
        if (!creating) values.put("attrName", saved.getString("attrName"));
        String refusal = sources.definerRefusal(actorId, domainId, copy);
        Map<String, SourceClass> classes = sources.sourceClasses(domainId);
        SourceClass chosen = classes.get(values.getString("className"));

        JSONArray classOptions = new JSONArray();
        classes.values().forEach(type -> classOptions.add(option(type.className(), type.label(), type.className(), null)));
        JSONArray fieldOptions = new JSONArray();
        if (chosen != null) chosen.textFields().forEach(f -> fieldOptions.add(option(f.name(), f.label(), f.name(), null)));
        JSONArray accountOptions = new JSONArray();
        PermissionAttributeSources.UNIQUE_ACCOUNT_FIELDS.forEach(account ->
                accountOptions.add(option(account, copy.get("attribute.account." + account), null, null)));
        JSONArray matchOptions = new JSONArray();
        PermissionAttributeSources.MATCH_MODES.forEach(match ->
                matchOptions.add(option(match, copy.get("user.field.derivedAttributes.match." + match), null, null)));

        boolean nameFixed = refusal != null || !creating;
        JSONArray fields = JSONArray.of(
                textField("/attrName", copy.get("attribute.field.attrName"), false, 100, null,
                        true, nameFixed,
                        refusal != null ? refusal : (nameFixed ? copy.get("attribute.field.attrName.fixed") : null),
                        copy.get("attribute.field.attrName.help"), null),
                input("/className", "attribute.field.className", selectControl(classOptions, false), refusal,
                        refusal != null, null, true, copy),
                input("/matchField", "attribute.field.matchField", selectControl(fieldOptions, false), refusal,
                        refusal != null, copy.get("attribute.field.textOnly"), false, copy),
                input("/accountField", "attribute.field.accountField", selectControl(accountOptions, false), refusal,
                        refusal != null, null, false, copy),
                input("/match", "attribute.field.match", selectControl(matchOptions, false), refusal,
                        refusal != null, null, false, copy),
                input("/valueField", "attribute.field.valueField", selectControl(fieldOptions, false), refusal,
                        refusal != null, copy.get("attribute.field.textOnly"), false, copy));
        JSONObject properties = new JSONObject();
        FIELDS.forEach(name -> properties.put(name, "attrName".equals(name)
                ? PanelFormFields.stringSchema(100) : PanelFormFields.schema("string")));
        JSONObject bodySchema = JSONObject.of("type", "object", "properties", properties,
                "required", JSONArray.from(FIELDS));
        return describe(fields, null, values, sources.problems(source(values), creating, domainId, copy), SAVE_PATH, bodySchema);
    }

    private static JSONObject input(String path, String labelKey, JSONObject control, String readOnlyReason,
            boolean readOnly, String help, boolean refreshOnChange, GovernancePanelCopy copy) {
        return field(path, copy.get(labelKey), control, PanelFormFields.schema("string"), true, readOnly,
                readOnly ? readOnlyReason : null, help, null, null, null, refreshOnChange);
    }

    private static JSONObject toRecord(PermissionAttributeSource source, Map<String, SourceClass> classes,
            GovernancePanelCopy copy) {
        SourceClass type = classes.get(source.className());
        JSONObject fields = JSONObject.of(
                "attrName", source.attrName(),
                "className", type == null ? source.className() : named(type.label(), type.className()),
                "matchField", fieldText(type, source.matchField()),
                "accountField", copy.get("attribute.account." + source.accountField()),
                "match", copy.get("user.field.derivedAttributes.match." + source.match()),
                "valueField", fieldText(type, source.valueField()),
                "reference", "{{principal." + source.attrName() + "}}");
        Map<String, String> labels = new LinkedHashMap<>();
        FIELDS.forEach(name -> labels.put(name, copy.get("attribute.field." + name)));
        labels.put("reference", copy.get("attribute.field.reference"));
        return GovernancePanelFormHelper.record(source.attrName(), TYPE, source.attrName(), null, fields, labels, null, null);
    }

    private static String fieldText(SourceClass type, String field) {
        SourceField definition = type == null ? null : type.fields().get(field);
        return definition == null ? field : named(definition.label(), definition.name());
    }

    private static String named(String label, String name) {
        return label.equals(name) ? name : label + " (" + name + ")";
    }

    private static JSONObject values(PermissionAttributeSource source) {
        return JSONObject.of("attrName", source.attrName(), "className", source.className(),
                "matchField", source.matchField(), "accountField", source.accountField(),
                "match", source.match(), "valueField", source.valueField());
    }

    private static PermissionAttributeSource source(JSONObject values) {
        return new PermissionAttributeSource(values.getString("attrName"), values.getString("className"),
                values.getString("matchField"), values.getString("accountField"), values.getString("valueField"),
                values.getString("match"));
    }
}
