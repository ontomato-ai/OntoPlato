package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.bean.metricView.MetricView;
import io.ontomato.dataengine.bean.metricView.MetricViewBinding;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.Audience;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.FirstPublicationOption;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.FirstPublicationOptions;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.ObjectPolicyCandidate;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.Selection;
import java.util.List;
import java.util.Map;

/** The owner's form description for a MetricView, including its embedded Function and its bindings. */
public final class MetricViewForm {
  public static final int NAME_MAX_LENGTH = 255;

  private MetricViewForm() {}

  private static final List<String> STATUSES =
      List.of(MetricView.STATUS_PENDING_REVIEW, MetricView.STATUS_PUBLISHED, MetricView.STATUS_UNUSED);

  public static JSONObject defaults() {
    JSONObject function = FunctionForm.defaultValues();
    return JSONObject.of(
        "name", "",
        "description", "",
        "origin", MetricView.ORIGIN_USER,
        "bindings", new JSONArray(),
        "status", MetricView.STATUS_PENDING_REVIEW,
        "matchQuestions", new JSONArray(),
        "function", function);
  }

  public static JSONObject describe(
      JSONObject values,
      List<ObjectNode> errors,
      String readOnlyReason,
      String lang,
      LangService langService) {
    return describe(values, errors, readOnlyReason, false, false, null, lang, langService);
  }

  /**
   * The form for {@code values} with the field errors the owner found in them. A draft may be malformed, so the fields
   * read only what is well formed and the errors say what is not.
   */
  public static JSONObject describe(
      JSONObject values,
      List<ObjectNode> errors,
      String readOnlyReason,
      boolean statusRefreshOnChange,
      boolean needsPublicationAccess,
      FirstPublicationOptions publicationOptions,
      String lang,
      LangService langService) {
    JSONObject function = object(values, "function");
    if (function == null) function = new JSONObject();
    JSONArray parameterDefs = parameterDefs(function);
    JSONArray fields = new JSONArray();
    fields.add(textField("/name", text(langService, lang, "PanelForm.name"), false, true, readOnlyReason, null, NAME_MAX_LENGTH));
    fields.add(textField("/description", text(langService, lang, "PanelForm.description"), true, false, readOnlyReason, null));
    fields.add(
        PanelFormFields.field(
            "/status",
            text(langService, lang, "PanelForm.status"),
            PanelFormFields.select(statusOptions(lang, langService)),
            JSONObject.of("type", "string", "enum", JSONArray.of(STATUSES.toArray())),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            statusRefreshOnChange));
    if (needsPublicationAccess && publicationOptions != null) {
      addPublicationAccessFields(fields, values, publicationOptions, readOnlyReason, true);
    }
    fields.add(
        PanelFormFields.field(
            "/matchQuestions",
            text(langService, lang, "PanelForm.matchQuestions"),
            PanelFormFields.stringArray(),
            PanelFormFields.arraySchema(PanelFormFields.schema("string")),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    fields.add(textField("/function/name", text(langService, lang, "PanelForm.functionName"), false, false, readOnlyReason, null, FunctionForm.NAME_MAX_LENGTH));
    fields.add(
        PanelFormFields.field(
            "/function/files",
            text(langService, lang, "PanelForm.files"),
            PanelFormFields.codeFiles(),
            PanelFormFields.arraySchema(PanelFormFields.schema("object")),
            true,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    fields.add(
        PanelFormFields.field(
            "/function/parameters",
            text(langService, lang, "PanelForm.parameters"),
            PanelFormFields.objectArray(
                FunctionForm.parameterFields(lang, langService, readOnlyReason),
                FunctionForm.defaultParameter(),
                null,
                "inline"),
            PanelFormFields.arraySchema(PanelFormFields.schema("object")),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            true));
    fields.add(
        PanelFormFields.field(
            "/function/returnDef/columnLabels",
            text(langService, lang, "PanelForm.columnLabels"),
            PanelFormFields.code("json"),
            PanelFormFields.schema("object"),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    fields.add(textField("/function/logic", text(langService, lang, "PanelForm.logic"), true, false, readOnlyReason, null));
    fields.add(bindingsField(parameterDefs, readOnlyReason, lang, langService));
    return JSONObject.of("fields", fields, "values", values, "errors", errors, "save", save());
  }

  private static JSONObject bindingsField(
      JSONArray parameterDefs, String readOnlyReason, String lang, LangService langService) {
    JSONArray itemFields = new JSONArray();
    itemFields.add(
        PanelFormFields.field(
            "/id",
            text(langService, lang, "PanelForm.bindingId"),
            PanelFormFields.hidden(),
            PanelFormFields.schema("string"),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    itemFields.add(textField("/name", text(langService, lang, "PanelForm.name"), false, false, readOnlyReason, null));
    itemFields.add(textField("/description", text(langService, lang, "PanelForm.description"), false, false, readOnlyReason, null));
    itemFields.add(
        PanelFormFields.field(
            "/matchQuestions",
            text(langService, lang, "PanelForm.matchQuestions"),
            PanelFormFields.stringArray(),
            PanelFormFields.arraySchema(PanelFormFields.schema("string")),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    JSONObject defaultItem =
        JSONObject.of("name", "", "description", "", "matchQuestions", new JSONArray(), "parameters", new JSONObject());
    for (int i = 0; i < parameterDefs.size(); i++) {
      JSONObject definition = parameterDefs.getJSONObject(i);
      String name = definition.getString("name");
      String type = definition.getString("type");
      String description = definition.getString("description");
      itemFields.add(
          PanelFormFields.field(
              "/parameters/" + PanelFormFields.pointer(name),
              name + (type == null ? "" : " (" + FunctionForm.parameterTypeLabel(type, lang, langService) + ")"),
              PanelFormFields.code("json"),
              parameterSchema(type),
              false,
              readOnlyReason != null,
              readOnlyReason,
              description,
              false));
      defaultItem.getJSONObject("parameters").put(name, null);
    }
    return PanelFormFields.field(
        "/bindings",
        text(langService, lang, "PanelForm.bindings"),
        PanelFormFields.objectArray(itemFields, defaultItem, "/id"),
        PanelFormFields.arraySchema(PanelFormFields.schema("object")),
        false,
        readOnlyReason != null,
        readOnlyReason,
        text(langService, lang, "PanelForm.metricBindingsHelp"),
        false);
  }

  /** The field errors of an incoming draft, empty when the owner accepts it; nothing is saved. */
  public static List<ObjectNode> fieldErrors(JSONObject values) {
    return fieldErrors(values, false, null, null, null);
  }

  /** The field errors of an incoming draft, including first-publication access scope checks when publishing for the first time. */
  public static List<ObjectNode> fieldErrors(
      JSONObject values,
      boolean needsPublicationAccess,
      FirstPublicationOptions publicationOptions,
      String lang,
      LangService langService) {
    PanelFormErrors errors = new PanelFormErrors();
    String name = errors.requiredString(values, "name", "/name");
    errors.maxLength(name, NAME_MAX_LENGTH, "/name", langService, lang);
    errors.optionalString(values, "description", "/description");
    Object status = values.get("status");
    if (status == null) errors.required("/status", "status is required");
    else if (!(status instanceof String statusText)) errors.invalidObject("/status", "expected a string");
    else if (!STATUSES.contains(statusText))
      errors.invalidOption("/status", "expected PENDING_REVIEW, PUBLISHED or UNUSED");
    if (needsPublicationAccess && publicationOptions != null) {
      validatePublicationAccess(values.get("publicationAccess"), publicationOptions, lang, langService)
          .recordError(errors);
    }
    errors.stringArray(values, "matchQuestions", "/matchQuestions");
    checkFunctionShape(values, errors, lang, langService);
    checkBindingShapes(values, errors);
    if (!errors.isEmpty()) return errors.list();

    Function function;
    try {
      function = Function.fromAsset(values);
    } catch (RuntimeException error) {
      errors.invalidObject("/function", error);
      return errors.list();
    }
    if (!Function.OPERATION_READ.equals(function.getOperation())) {
      errors.invalidOption("/function/operation", "expected OPERATION_READ");
      return errors.list();
    }
    MetricView metric;
    try {
      metric = values.to(MetricView.class);
      metric.setFunction(function);
    } catch (RuntimeException error) {
      errors.invalidObject("/bindings", error);
      return errors.list();
    }
    List<MetricViewBinding> bindings = metric.getBindings() == null ? List.of() : metric.getBindings();
    checkBindingParameterValues(function, bindings, errors, lang, langService);
    if (!errors.isEmpty()) return errors.list();
    try {
      MetricViewBindings.validate(function, bindings);
    } catch (RuntimeException error) {
      errors.invalidObject("/bindings", error);
    }
    return errors.list();
  }

  private static void checkBindingParameterValues(
      Function function,
      List<MetricViewBinding> bindings,
      PanelFormErrors errors,
      String lang,
      LangService langService) {
    List<Parameter> parameters = function.getParameters();
    if (parameters == null || parameters.isEmpty()) return;
    for (int i = 0; i < bindings.size(); i++) {
      JSONObject values = bindings.get(i).getParameters();
      if (values == null) continue;
      for (Parameter parameter : parameters) {
        String name = parameter.getName();
        String type = parameter.getType();
        if (name == null || name.isBlank() || type == null || !Parameter.TYPES.contains(type)) continue;
        String pointer = "/bindings/" + i + "/parameters/" + PanelFormFields.pointer(name);
        if (!values.containsKey(name)) {
          errors.required(pointer, FunctionForm.parameterValueRequiredMessage(lang, langService));
        } else if (!MetricViewBindings.acceptsDeclared(type, values.get(name), true)) {
          FunctionForm.recordParameterValueError(errors, pointer, type, lang, langService);
        }
      }
    }
  }

  public static void requireValidLengths(MetricView metric, String lang, LangService langService) {
    if (metric == null) return;
    PanelFormFields.requireMaxLength(
        metric.getName(), NAME_MAX_LENGTH, "METRIC_VIEW_NAME_TOO_LONG", "/name", langService, lang);
    FunctionForm.requireValidLengths(metric.getFunction(), "/function", lang, langService);
  }

  private static void checkFunctionShape(
      JSONObject values, PanelFormErrors errors, String lang, LangService langService) {
    Object raw = values.get("function");
    if (!(raw instanceof Map<?, ?>)) {
      errors.invalidObject("/function", "expected an embedded Function object");
      return;
    }
    JSONObject function = values.getJSONObject("function");
    String functionName = errors.optionalString(function, "name", "/function/name");
    errors.maxLength(functionName, FunctionForm.NAME_MAX_LENGTH, "/function/name", langService, lang);
    FunctionForm.checkFiles(function.get("files"), errors, "/function");
    FunctionForm.checkParameters(function.get("parameters"), errors, "/function", false, lang, langService);
    JSONObject returnDef = errors.objectField(function, "returnDef", "/function/returnDef");
    if (returnDef != null) errors.objectField(returnDef, "columnLabels", "/function/returnDef/columnLabels");
  }

  private static void checkBindingShapes(JSONObject values, PanelFormErrors errors) {
    Object raw = values.get("bindings");
    if (raw == null) return;
    if (!(raw instanceof List<?> list)) {
      errors.invalidArray("/bindings", "expected an array of bindings");
      return;
    }
    JSONArray bindingsJson = values.getJSONArray("bindings");
    for (int i = 0; i < list.size(); i++) {
      Object item = list.get(i);
      if (!(item instanceof Map<?, ?>)) {
        errors.invalidObject("/bindings/" + i, "expected a binding object");
        continue;
      }
      JSONObject binding = bindingsJson.getJSONObject(i);
      String base = "/bindings/" + i;
      errors.optionalString(binding, "id", base + "/id");
      errors.requiredString(binding, "name", base + "/name");
      errors.optionalString(binding, "description", base + "/description");
      errors.stringArray(binding, "matchQuestions", base + "/matchQuestions");
      errors.requiredObject(binding, "parameters", base + "/parameters");
    }
  }

  public record PublicationAccessValidation(
      Selection selection,
      String refusalCode,
      String errorField,
      String errorCode,
      String errorMessage) {
    public boolean valid() {
      return errorField == null;
    }

    public void recordError(PanelFormErrors errors) {
      if (valid()) return;
      if ("required".equals(errorCode)) errors.required(errorField, errorMessage);
      else errors.invalidOption(errorField, errorMessage);
    }

    public Selection requireSelection() {
      if (!valid()) throw new OwnerFieldRefusal(refusalCode, errorField, errorCode, errorMessage);
      return selection;
    }

    public List<ObjectNode> errors() {
      if (valid()) return List.of();
      PanelFormErrors list = new PanelFormErrors();
      recordError(list);
      return list.list();
    }
  }

  static void addPublicationAccessFields(
      JSONArray fields,
      JSONObject values,
      FirstPublicationOptions publicationOptions,
      String readOnlyReason,
      boolean required) {
    List<ObjectPolicyCandidate> candidates = publicationOptions.policies();
    JSONObject access = object(values, "publicationAccess");
    if (access == null) {
      access = JSONObject.of("kind", publicationOptions.defaultKind().name());
      values.put("publicationAccess", access);
    }
    String accessKind = access.getString("kind");
    JSONArray allowedKinds = new JSONArray();
    for (FirstPublicationOption opt : publicationOptions.options()) {
      allowedKinds.add(opt.kind().name());
    }
    JSONObject kindField = PanelFormFields.field(
        "/publicationAccess/kind",
        publicationOptions.fieldLabel(),
        PanelFormFields.select(publicationAccessKindOptions(publicationOptions)),
        JSONObject.of("type", "string", "enum", allowedKinds),
        required,
        readOnlyReason != null,
        readOnlyReason,
        publicationOptions.fieldHelp(),
        publicationOptions.canSelectPolicy());
    kindField.put("defaultValue", publicationOptions.defaultKind().name());
    fields.add(kindField);
    if (publicationOptions.canSelectPolicy() && "policy".equals(accessKind)) {
      fields.add(
          PanelFormFields.field(
              "/publicationAccess/policyId",
              publicationOptions.policyFieldLabel(),
              PanelFormFields.select(policySelectOptions(candidates)),
              JSONObject.of("type", "string", "minLength", 1),
              required,
              readOnlyReason != null,
              readOnlyReason,
              candidates.isEmpty() ? publicationOptions.noPoliciesHelp() : null,
              false));
    }
  }

  /**
   * Single validation and parsing rule for a metric view's first-publication access scope, shared by form draft
   * validation ({@link #fieldErrors}) and save ({@code /metricView/save}).
   */
  public static PublicationAccessValidation validatePublicationAccess(
      Object raw,
      FirstPublicationOptions publicationOptions,
      String lang,
      LangService langService) {
    if (raw == null) {
      return new PublicationAccessValidation(Selection.SELF, null, null, null, null);
    }
    if (!(raw instanceof Map<?, ?> access)) {
      return new PublicationAccessValidation(
          null,
          "FIRST_PUBLICATION_AUDIENCE_INVALID",
          "/publicationAccess/kind",
          "invalid_option",
          message(langService, lang, "PanelForm.publicationAccess.invalidKind",
              "Access scope must be self, domain, or policy"));
    }
    Object rawKind = access.get("kind");
    if (!(rawKind instanceof String kind) || kind.isBlank()) {
      return new PublicationAccessValidation(
          null,
          "FIRST_PUBLICATION_AUDIENCE_REQUIRED",
          "/publicationAccess/kind",
          "required",
          message(langService, lang, "PanelForm.publicationAccess.required",
              "Choose an access scope for first publication"));
    }
    if ("self".equals(kind)) {
      return new PublicationAccessValidation(Selection.SELF, null, null, null, null);
    }
    if ("domain".equals(kind)) {
      return new PublicationAccessValidation(new Selection(Audience.domain, null), null, null, null, null);
    }
    if (!"policy".equals(kind)) {
      return new PublicationAccessValidation(
          null,
          "FIRST_PUBLICATION_AUDIENCE_INVALID",
          "/publicationAccess/kind",
          "invalid_option",
          message(langService, lang, "PanelForm.publicationAccess.invalidKind",
              "Access scope must be self, domain, or policy"));
    }
    if (publicationOptions == null || !publicationOptions.canSelectPolicy()) {
      return new PublicationAccessValidation(
          null,
          "FIRST_PUBLICATION_POLICY_FORBIDDEN",
          "/publicationAccess/kind",
          "invalid_option",
          message(langService, lang, "PanelForm.publicationAccess.policyForbidden",
              "Only users with permission policy change access may publish directly to a specific policy"));
    }
    Object rawPolicy = access.get("policyId");
    String policyId = rawPolicy instanceof String s ? s.trim() : null;
    if (policyId == null || policyId.isBlank()) {
      return new PublicationAccessValidation(
          null,
          "FIRST_PUBLICATION_POLICY_REQUIRED",
          "/publicationAccess/policyId",
          "required",
          message(langService, lang, "PanelForm.publicationAccess.policyRequired",
              "Select an object policy"));
    }
    List<ObjectPolicyCandidate> candidates = publicationOptions.policies();
    if (candidates.stream().noneMatch(candidate -> policyId.equals(candidate.id()))) {
      return new PublicationAccessValidation(
          null,
          "FIRST_PUBLICATION_POLICY_INVALID",
          "/publicationAccess/policyId",
          "invalid_option",
          message(langService, lang, "PanelForm.publicationAccess.invalidPolicy",
              "Selected object policy does not exist or is not an object policy"));
    }
    return new PublicationAccessValidation(new Selection(Audience.policy, policyId), null, null, null, null);
  }

  private static JSONArray publicationAccessKindOptions(FirstPublicationOptions publicationOptions) {
    JSONArray options = new JSONArray();
    for (FirstPublicationOption opt : publicationOptions.options()) {
      options.add(PanelFormFields.option(
          opt.kind().name(),
          opt.label(),
          opt.description(),
          opt.disabled(),
          opt.disabledReason()));
    }
    return options;
  }

  private static JSONArray policySelectOptions(List<ObjectPolicyCandidate> policyCandidates) {
    JSONArray options = new JSONArray();
    for (ObjectPolicyCandidate candidate : policyCandidates) {
      String label = candidate.name() == null || candidate.name().isBlank() ? candidate.id() : candidate.name();
      options.add(PanelFormFields.option(candidate.id(), label));
    }
    return options;
  }

  private static String message(LangService langService, String lang, String key, String fallback) {
    return langService == null || lang == null ? fallback : langService.get(lang, key);
  }

  private static JSONArray statusOptions(String lang, LangService langService) {
    JSONArray options = new JSONArray();
    options.add(PanelFormFields.option(MetricView.STATUS_PENDING_REVIEW, text(langService, lang, "PanelForm.status.pendingReview")));
    options.add(PanelFormFields.option(MetricView.STATUS_PUBLISHED, text(langService, lang, "PanelForm.status.published")));
    options.add(PanelFormFields.option(MetricView.STATUS_UNUSED, text(langService, lang, "PanelForm.status.unused")));
    return options;
  }

  /** The parameter definitions with a name; a malformed draft contributes only the ones it states well. */
  private static JSONArray parameterDefs(JSONObject function) {
    Object raw = function.get("parameters");
    JSONArray defs = new JSONArray();
    if (raw instanceof List<?> list)
      for (Object item : list)
        if (item instanceof Map<?, ?> && JSONObject.from(item).get("name") instanceof String name && !name.isBlank())
          defs.add(JSONObject.from(item));
    return defs;
  }

  private static JSONObject object(JSONObject parent, String key) {
    return parent.get(key) instanceof Map<?, ?> ? parent.getJSONObject(key) : null;
  }

  private static JSONObject parameterSchema(String type) {
    if (type == null) return new JSONObject();
    return switch (type) {
      case Parameter.TYPE_STRING, Parameter.TYPE_TIME -> JSONObject.of("type", JSONArray.of("string", "null"));
      case Parameter.TYPE_NUMBER -> JSONObject.of("type", JSONArray.of("number", "null"));
      case Parameter.TYPE_STRING_ARRAY, Parameter.TYPE_TIME_ARRAY ->
          JSONObject.of("type", JSONArray.of("array", "null"), "items", PanelFormFields.schema("string"));
      case Parameter.TYPE_NUMBER_ARRAY ->
          JSONObject.of("type", JSONArray.of("array", "null"), "items", PanelFormFields.schema("number"));
      case Parameter.TYPE_ONTOOBJ ->
          JSONObject.of("type", JSONArray.of("object", "null"));
      case Parameter.TYPE_DATASET ->
          JSONObject.of("type", JSONArray.of("array", "null"), "items", PanelFormFields.schema("object"));
      default -> new JSONObject();
    };
  }

  private static JSONObject textField(
      String path, String label, boolean multiline, boolean required, String readOnlyReason, String help) {
    return textField(path, label, multiline, required, readOnlyReason, help, null);
  }

  private static JSONObject textField(
      String path,
      String label,
      boolean multiline,
      boolean required,
      String readOnlyReason,
      String help,
      Integer maxLength) {
    return PanelFormFields.textField(
        path,
        label,
        multiline,
        null,
        maxLength,
        required,
        readOnlyReason != null,
        readOnlyReason,
        help,
        false);
  }

  private static JSONObject save() {
    JSONObject properties = new JSONObject();
    properties.put("id", PanelFormFields.schema("string"));
    properties.put("name", PanelFormFields.stringSchema(1, NAME_MAX_LENGTH));
    properties.put("description", PanelFormFields.schema("string"));
    properties.put("status", JSONObject.of("type", "string", "enum", JSONArray.of(STATUSES.toArray())));
    properties.put("publicationAccess", PanelFormFields.schema("object"));
    properties.put("matchQuestions", PanelFormFields.arraySchema(PanelFormFields.schema("string")));
    properties.put("function", PanelFormFields.schema("object"));
    properties.put("bindings", PanelFormFields.arraySchema(PanelFormFields.schema("object")));
    properties.put("explanationRef", PanelFormFields.schema("string"));
    return JSONObject.of(
        "method", "POST",
        "path", "/metricView/save",
        "bodySchema", JSONObject.of("type", "object", "properties", properties, "required", JSONArray.of("name", "function")));
  }

  private static String text(LangService langService, String lang, String key) {
    return langService.get(lang, key);
  }
}
