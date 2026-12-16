package io.ontomato.dataengine.service;

import com.alibaba.fastjson2.JSONArray;
import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.node.ObjectNode;
import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies.FirstPublicationOptions;
import java.util.List;
import java.util.Map;

/** The owner's form description for a Function: its read or write fields follow its operation. */
public final class FunctionForm {
  public static final int NAME_MAX_LENGTH = 255;

  private FunctionForm() {}

  private static final List<String> PARAMETER_TYPES =
      List.of(
          Parameter.TYPE_STRING,
          Parameter.TYPE_NUMBER,
          Parameter.TYPE_TIME,
          Parameter.TYPE_STRING_ARRAY,
          Parameter.TYPE_NUMBER_ARRAY,
          Parameter.TYPE_TIME_ARRAY,
          Parameter.TYPE_ONTOOBJ,
          Parameter.TYPE_DATASET);

  private static final List<String> WRITE_PARAMETER_TYPES =
      List.of(
          Parameter.TYPE_STRING,
          Parameter.TYPE_NUMBER,
          Parameter.TYPE_TIME,
          Parameter.TYPE_STRING_ARRAY,
          Parameter.TYPE_NUMBER_ARRAY,
          Parameter.TYPE_TIME_ARRAY,
          Parameter.TYPE_ONTOOBJ,
          Parameter.TYPE_DATASET,
          Parameter.TYPE_FILE);

  public static JSONObject defaultValues() {
    return JSONObject.of(
        "name", "",
        "description", "",
        "origin", Function.ORIGIN_USER,
        "operation", Function.OPERATION_READ,
        "parameters", new JSONArray(),
        "returnDef",
            JSONObject.of(
                "isVoid", false,
                "outKeyRefs", new JSONArray(),
                "value", new JSONObject(),
                "classNames", new JSONArray()),
        "files", JSONArray.of(JSONObject.of("path", FunctionPackage.ENTRY_PATH, "content", "")),
        "logic", "");
  }

  /** The form for {@code values} with the field errors the owner found in them. */
  public static JSONObject describe(
      JSONObject values,
      List<ObjectNode> errors,
      boolean existing,
      String readOnlyReason,
      String operationReadOnlyReason,
      String lang,
      LangService langService) {
    return describe(values, errors, existing, existing, readOnlyReason, operationReadOnlyReason, null, lang, langService);
  }

  public static JSONObject describe(
      JSONObject values,
      List<ObjectNode> errors,
      boolean existing,
      boolean published,
      String readOnlyReason,
      String operationReadOnlyReason,
      FirstPublicationOptions publicationOptions,
      String lang,
      LangService langService) {
    String operation = values.getString("operation");
    boolean write = Function.OPERATION_WRITE.equals(operation);
    boolean product = Function.OPERATION_PRODUCT.equals(operation);
    JSONArray fields = new JSONArray();
    fields.add(
        PanelFormFields.textField(
            "/name",
            text(langService, lang, "PanelForm.name"),
            false,
            null,
            NAME_MAX_LENGTH,
            true,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    fields.add(
        PanelFormFields.field(
            "/description",
            text(langService, lang, "PanelForm.description"),
            PanelFormFields.text(true),
            PanelFormFields.schema("string"),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    String operationReason = readOnlyReason != null ? readOnlyReason : (existing ? operationReadOnlyReason : null);
    JSONArray operationEnum = product
        ? JSONArray.of(Function.OPERATION_READ, Function.OPERATION_WRITE, Function.OPERATION_PRODUCT)
        : JSONArray.of(Function.OPERATION_READ, Function.OPERATION_WRITE);
    JSONObject operationControl = PanelFormFields.select(operationOptions(lang, langService, product));
    operationControl.put("presentation", "radio");
    fields.add(
        PanelFormFields.field(
            "/operation",
            text(langService, lang, "PanelForm.operation"),
            operationControl,
            JSONObject.of("type", "string", "enum", operationEnum),
            false,
            readOnlyReason != null || existing,
            operationReason,
            null,
            true));
    if (product) {
      fields.add(
          PanelFormFields.field(
              "/sourceArtifact",
              text(langService, lang, "PanelForm.sourceArtifact"),
              PanelFormFields.code("json"),
              PanelFormFields.schema("object"),
              false,
              true,
              readOnlyReason,
              null,
              false));
    } else {
      fields.add(
          PanelFormFields.field(
              "/files",
              text(langService, lang, "PanelForm.files"),
              PanelFormFields.codeFiles(),
              PanelFormFields.arraySchema(PanelFormFields.schema("object")),
              true,
              readOnlyReason != null,
              readOnlyReason,
              null,
              false));
      JSONObject parametersControl =
          PanelFormFields.objectArray(parameterFields(lang, langService, readOnlyReason, write), defaultParameter(), null);
      parametersControl.put("presentation", "inline");
      fields.add(
          PanelFormFields.field(
              "/parameters",
              text(langService, lang, "PanelForm.parameters"),
              parametersControl,
              PanelFormFields.arraySchema(PanelFormFields.schema("object")),
              false,
              readOnlyReason != null,
              readOnlyReason,
              null,
              false));
      if (!write) {
        fields.add(
            PanelFormFields.field(
                "/returnDef/columnLabels",
                text(langService, lang, "PanelForm.columnLabels"),
                PanelFormFields.code("json"),
                PanelFormFields.schema("object"),
                false,
                readOnlyReason != null,
                readOnlyReason,
                null,
                false));
      }
      fields.add(
          PanelFormFields.field(
              "/logic",
              text(langService, lang, "PanelForm.logic"),
              PanelFormFields.text(true),
              PanelFormFields.schema("string"),
              false,
              readOnlyReason != null,
              readOnlyReason,
              null,
              false));
      if (!write && !published && publicationOptions != null) {
        MetricViewForm.addPublicationAccessFields(fields, values, publicationOptions, readOnlyReason, false);
      }
    }
    return JSONObject.of("fields", fields, "values", values, "errors", errors, "save", save());
  }

  /** The field errors of an incoming draft, empty when the owner accepts it; nothing is saved. */
  public static List<ObjectNode> fieldErrors(JSONObject values) {
    return fieldErrors(values, null, null);
  }

  /** The field errors of an incoming draft, localized to {@code lang} when provided. */
  public static List<ObjectNode> fieldErrors(JSONObject values, String lang, LangService langService) {
    PanelFormErrors errors = new PanelFormErrors();
    String name = errors.requiredString(values, "name", "/name");
    errors.maxLength(name, NAME_MAX_LENGTH, "/name", langService, lang);
    errors.optionalString(values, "description", "/description");
    Object rawOperation = values.get("operation");
    String operation = null;
    if (rawOperation == null) errors.required("/operation", "operation is required");
    else if (!(rawOperation instanceof String text)) errors.invalidObject("/operation", "expected a string");
    else {
      operation = text;
      if (!(Function.OPERATION_READ.equals(text) || Function.OPERATION_WRITE.equals(text)))
        errors.invalidOption("/operation", "expected OPERATION_READ or OPERATION_WRITE");
    }
    checkFiles(values.get("files"), errors, "");
    checkParameters(values.get("parameters"), errors, "", Function.OPERATION_WRITE.equals(operation), lang, langService);
    JSONObject returnDef = errors.objectField(values, "returnDef", "/returnDef");
    if (Function.OPERATION_READ.equals(operation)) {
      if (returnDef != null) errors.objectField(returnDef, "columnLabels", "/returnDef/columnLabels");
    }
    if (!errors.isEmpty()) return errors.list();
    try {
      Function.fromInput(values);
    } catch (RuntimeException error) {
      // The Function is the whole form here, so a definition it cannot take is an error on the whole value.
      errors.invalidObject("/", error);
    }
    return errors.list();
  }

  public static void checkFiles(Object raw, PanelFormErrors errors, String prefix) {
    String path = prefix + "/files";
    if (raw == null) {
      errors.required(path, "files is required");
      return;
    }
    try {
      FunctionPackage.normalize(FunctionPackage.parseFilesInput(raw));
    } catch (IllegalArgumentException error) {
      errors.invalidObject(path, error.getMessage());
    }
  }

  public static void checkParameters(Object raw, PanelFormErrors errors, String prefix) {
    checkParameters(raw, errors, prefix, false, null, null);
  }

  public static void checkParameters(Object raw, PanelFormErrors errors, String prefix, boolean allowFile) {
    checkParameters(raw, errors, prefix, allowFile, null, null);
  }

  public static void checkParameters(
      Object raw, PanelFormErrors errors, String prefix, boolean allowFile, String lang, LangService langService) {
    if (raw == null) return;
    if (!(raw instanceof List<?> list)) {
      errors.invalidArray(prefix + "/parameters", "expected an array of parameter definitions");
      return;
    }
    List<String> allowed = allowFile ? WRITE_PARAMETER_TYPES : PARAMETER_TYPES;
    for (int i = 0; i < list.size(); i++) {
      Object item = list.get(i);
      if (!(item instanceof Map<?, ?>)) {
        errors.invalidObject(prefix + "/parameters/" + i, "expected a parameter definition object");
        continue;
      }
      JSONObject parameter = JSONObject.from(item);
      String base = prefix + "/parameters/" + i;
      errors.optionalString(parameter, "name", base + "/name");
      errors.optionalString(parameter, "type", base + "/type");
      errors.optionalString(parameter, "description", base + "/description");
      Object type = parameter.get("type");
      if (type != null) {
        if (!(type instanceof String text && allowed.contains(text))) {
          errors.invalidOption(base + "/type", parameterTypeUnsupportedMessage(lang, langService));
        } else if (!MetricViewBindings.acceptsDeclared(text, parameter.get("value"), !allowFile)) {
          recordParameterValueError(errors, base + "/type", text, lang, langService);
        }
      }
      errors.stringArray(parameter, "classNames", base + "/classNames");
    }
  }

  public static void requireValidLengths(
      Function function, String fieldPrefix, String lang, LangService langService) {
    if (function == null) return;
    PanelFormFields.requireMaxLength(
        function.getName(),
        NAME_MAX_LENGTH,
        "FUNCTION_NAME_TOO_LONG",
        fieldPrefix + "/name",
        langService,
        lang);
  }

  public static void requireValidParametersForOperation(Function function, String fieldPrefix) {
    requireValidParametersForOperation(function, fieldPrefix, null, null);
  }

  public static void requireValidParametersForOperation(
      Function function, String fieldPrefix, String lang, LangService langService) {
    if (function == null) return;
    boolean write = Function.OPERATION_WRITE.equals(function.getOperation());
    if (!write && Parameter.hasFileParameter(function.getParameters())) {
      throw new OwnerFieldRefusal(
          "FUNCTION_PARAMETER_TYPE_UNSUPPORTED",
          fieldPrefix + "/parameters",
          "invalid_option",
          "TYPE_FILE parameters are only supported on write Actions");
    }
    List<Parameter> parameters = function.getParameters();
    if (parameters == null) return;
    for (int i = 0; i < parameters.size(); i++) {
      Parameter parameter = parameters.get(i);
      if (parameter == null || parameter.getType() == null || !Parameter.TYPES.contains(parameter.getType())) continue;
      if (!MetricViewBindings.acceptsDeclared(parameter.getType(), parameter.getValue(), !write)) {
        throw new OwnerFieldRefusal(
            "FUNCTION_PARAMETER_VALUE_INVALID",
            fieldPrefix + "/parameters/" + i + "/type",
            parameterValueErrorCode(parameter.getType()),
            parameterValueErrorMessage(parameter.getType(), lang, langService));
      }
    }
  }

  public static JSONArray parameterFields(String lang, LangService langService, String readOnlyReason) {
    return parameterFields(lang, langService, readOnlyReason, false);
  }

  public static JSONArray parameterFields(
      String lang, LangService langService, String readOnlyReason, boolean allowFile) {
    List<String> allowed = allowFile ? WRITE_PARAMETER_TYPES : PARAMETER_TYPES;
    JSONArray fields = new JSONArray();
    fields.add(
        PanelFormFields.field(
            "/name",
            text(langService, lang, "PanelForm.name"),
            PanelFormFields.text(false),
            PanelFormFields.schema("string"),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    fields.add(
        PanelFormFields.field(
            "/type",
            text(langService, lang, "PanelForm.parameter.type"),
            PanelFormFields.select(parameterTypeOptions(allowed, lang, langService)),
            JSONObject.of("type", "string", "enum", JSONArray.of(allowed.toArray())),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    fields.add(
        PanelFormFields.field(
            "/description",
            text(langService, lang, "PanelForm.parameter.description"),
            PanelFormFields.text(false),
            PanelFormFields.schema("string"),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    fields.add(
        PanelFormFields.field(
            "/sample",
            text(langService, lang, "PanelForm.parameter.sample"),
            PanelFormFields.text(false),
            new JSONObject(),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    fields.add(
        PanelFormFields.field(
            "/classNames",
            text(langService, lang, "PanelForm.parameter.classNames"),
            PanelFormFields.stringArray(),
            PanelFormFields.arraySchema(PanelFormFields.schema("string")),
            false,
            readOnlyReason != null,
            readOnlyReason,
            null,
            false));
    return fields;
  }

  public static JSONObject defaultParameter() {
    JSONObject parameter = new JSONObject();
    parameter.put("name", "");
    parameter.put("type", Parameter.TYPE_STRING);
    parameter.put("description", "");
    parameter.put("sample", "");
    parameter.put("value", null);
    parameter.put("classNames", new JSONArray());
    return parameter;
  }

  private static JSONArray operationOptions(String lang, LangService langService, boolean includeProduct) {
    JSONArray options = new JSONArray();
    options.add(PanelFormFields.option(Function.OPERATION_READ, text(langService, lang, "PanelForm.operation.read")));
    options.add(PanelFormFields.option(Function.OPERATION_WRITE, text(langService, lang, "PanelForm.operation.write")));
    if (includeProduct) {
      options.add(PanelFormFields.option(Function.OPERATION_PRODUCT, text(langService, lang, "PanelForm.operation.product")));
    }
    return options;
  }

  private static JSONArray parameterTypeOptions(List<String> types, String lang, LangService langService) {
    JSONArray options = new JSONArray();
    for (String type : types)
      options.add(PanelFormFields.option(type, parameterTypeLabel(type, lang, langService)));
    return options;
  }

  static String parameterTypeLabel(String type, String lang, LangService langService) {
    String key = switch (type) {
      case Parameter.TYPE_STRING -> "PanelForm.parameter.type.string";
      case Parameter.TYPE_NUMBER -> "PanelForm.parameter.type.number";
      case Parameter.TYPE_TIME -> "PanelForm.parameter.type.time";
      case Parameter.TYPE_STRING_ARRAY -> "PanelForm.parameter.type.stringArray";
      case Parameter.TYPE_NUMBER_ARRAY -> "PanelForm.parameter.type.numberArray";
      case Parameter.TYPE_TIME_ARRAY -> "PanelForm.parameter.type.timeArray";
      case Parameter.TYPE_ONTOOBJ -> "PanelForm.parameter.type.object";
      case Parameter.TYPE_DATASET -> "PanelForm.parameter.type.objectArray";
      case Parameter.TYPE_FILE -> "PanelForm.parameter.type.file";
      default -> null;
    };
    return key == null ? type : text(langService, lang, key);
  }

  public static String parameterValueErrorCode(String type) {
    if (type == null) return "invalid_object";
    return switch (type) {
      case Parameter.TYPE_NUMBER -> "invalid_number";
      case Parameter.TYPE_STRING_ARRAY,
          Parameter.TYPE_NUMBER_ARRAY,
          Parameter.TYPE_TIME_ARRAY,
          Parameter.TYPE_DATASET -> "invalid_array";
      default -> "invalid_object";
    };
  }

  public static void recordParameterValueError(
      PanelFormErrors errors, String field, String type, String lang, LangService langService) {
    String message = parameterValueErrorMessage(type, lang, langService);
    switch (parameterValueErrorCode(type)) {
      case "invalid_number" -> errors.invalidNumber(field, message);
      case "invalid_array" -> errors.invalidArray(field, message);
      default -> errors.invalidObject(field, message);
    }
  }

  public static String parameterValueErrorMessage(String type, String lang, LangService langService) {
    if (type == null) return message(langService, lang, "PanelForm.error.parameterType.unsupported", "Unsupported parameter type.");
    return switch (type) {
      case Parameter.TYPE_STRING -> message(langService, lang, "PanelForm.error.parameterValue.string", "Must be a string.");
      case Parameter.TYPE_NUMBER -> message(langService, lang, "PanelForm.error.parameterValue.number", "Must be a number.");
      case Parameter.TYPE_TIME -> message(langService, lang, "PanelForm.error.parameterValue.time", "Must be a time string.");
      case Parameter.TYPE_STRING_ARRAY -> message(langService, lang, "PanelForm.error.parameterValue.stringArray", "Must be an array of strings.");
      case Parameter.TYPE_NUMBER_ARRAY -> message(langService, lang, "PanelForm.error.parameterValue.numberArray", "Must be an array of numbers.");
      case Parameter.TYPE_TIME_ARRAY -> message(langService, lang, "PanelForm.error.parameterValue.timeArray", "Must be an array of time strings.");
      case Parameter.TYPE_ONTOOBJ -> message(langService, lang, "PanelForm.error.parameterValue.object", "Must be a JSON object.");
      case Parameter.TYPE_DATASET -> message(langService, lang, "PanelForm.error.parameterValue.objectArray", "Must be a JSON array of objects.");
      case Parameter.TYPE_FILE -> message(langService, lang, "PanelForm.error.parameterValue.file", "Must be a file object.");
      default -> parameterTypeUnsupportedMessage(lang, langService);
    };
  }

  public static String parameterValueRequiredMessage(String lang, LangService langService) {
    return message(langService, lang, "PanelForm.error.parameterValue.required", "A parameter value is required.");
  }

  public static String parameterTypeUnsupportedMessage(String lang, LangService langService) {
    return message(langService, lang, "PanelForm.error.parameterType.unsupported", "Unsupported parameter type.");
  }

  private static String message(LangService langService, String lang, String key, String fallback) {
    if (langService == null || lang == null) return fallback;
    String value = langService.get(lang, key);
    return value == null || value.isBlank() ? fallback : value;
  }

  /**
   * A read function saved before its column labels were kept names its columns by its query analysis's outputs, and one
   * with no analysis yet (a new one) starts from no labels, as the page always showed them; saving the form keeps them.
   */
  public static void labelColumnsFromAnalysis(JSONObject function) {
    JSONObject returnDef = function.getJSONObject("returnDef");
    if (!Function.OPERATION_READ.equals(function.getString("operation")) || returnDef == null
        || returnDef.get("columnLabels") != null) return;
    JSONObject analysis = returnDef.getJSONObject("sourceAnalysis");
    JSONArray nodes = analysis == null || analysis.getJSONArray("nodes") == null ? new JSONArray() : analysis.getJSONArray("nodes");
    JSONObject labels = new JSONObject();
    for (int i = 0; i < nodes.size(); i++) {
      JSONObject node = nodes.getJSONObject(i);
      if ("output".equals(node.getString("kind"))) labels.put(node.getString("key"), node.getString("label"));
    }
    returnDef.put("columnLabels", labels);
  }

  private static JSONObject save() {
    JSONObject properties = new JSONObject();
    properties.put("id", PanelFormFields.schema("string"));
    properties.put("name", PanelFormFields.stringSchema(1, NAME_MAX_LENGTH));
    properties.put("description", PanelFormFields.schema("string"));
    properties.put(
        "operation",
        JSONObject.of("type", "string", "enum", JSONArray.of(Function.OPERATION_READ, Function.OPERATION_WRITE)));
    properties.put("files", PanelFormFields.arraySchema(PanelFormFields.schema("object")));
    properties.put("returnDef", PanelFormFields.schema("object"));
    properties.put("parameters", PanelFormFields.arraySchema(PanelFormFields.schema("object")));
    properties.put("logic", PanelFormFields.schema("string"));
    properties.put("explanationRef", PanelFormFields.schema("string"));
    return JSONObject.of(
        "method", "POST",
        "path", "/function/save",
        "bodySchema", JSONObject.of("type", "object", "properties", properties, "required", JSONArray.of("name", "operation")));
  }

  private static String text(LangService langService, String lang, String key) {
    return langService.get(lang, key);
  }
}
