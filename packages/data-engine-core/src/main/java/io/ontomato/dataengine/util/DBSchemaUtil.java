package io.ontomato.dataengine.util;

import com.alibaba.fastjson2.JSON;
import io.ontomato.dataengine.bean.function.Parameter;
import io.ontomato.dataengine.service.OntologyInterfaceRegistry;

import java.util.*;

public class DBSchemaUtil {

    public static final String KEY_DATASET_DESC = "KEY_DATASET_DESC";
    public static final String KEY_CLASS_DEF = "KEY_CLASS_DEF";
    public static final String KEY_RELATIONSHIP_DEF = "KEY_RELATIONSHIP_DEF";

    public static String normalizeClassName(String className, List<Map<String, Object>> classDefs) {
        if (className == null) {
            return null;
        }
        for (Map<String, Object> classDef : classDefs) {
            String formalName = (String)classDef.get("className");
            if (className.equals(formalName)) {
                return formalName;
            }
        }
        for (Map<String, Object> classDef : classDefs) {
            String formalName = (String)classDef.get("className");
            // Bare schemas accept the "/customers" form, and schemas that use a leading slash
            // (for example the M3 adapter) accept the bare "customers" form too. Always return the
            // schema's own spelling so the adapter receives the name it expects.
            if (!formalName.startsWith("/") && className.equals("/" + formalName)) {
                return formalName;
            }
            if (formalName.startsWith("/") && className.equals(formalName.substring(1))) {
                return formalName;
            }
        }
        return className;
    }

    /** Builds parameters from the object list defined by the parameters; the field mapping and baseline are exactly the same as those parsed from the body, and are shared by the test tools and all submission paths. */
    public static List<Parameter> buildParameters(List<Map> defs, List<Map<String, Object>> classDefs) {
        List<Parameter> parameters = new ArrayList<Parameter>();
        for (int i = 0; i < defs.size(); i++) {
            Map def = defs.get(i);
            String field = "parameterDefs[" + i + "].";
            Parameter parameter = new Parameter();
            parameter.setName(str(def.get("name"), field + "name"));
            parameter.setType(str(def.get("type"), field + "type"));
            parameter.setDescription(str(def.get("description"), field + "description"));
            Object value = ParameterValues.normalize(parameter.getType(), def.get("value"));
            parameter.setValue(value);
            parameter.setSample(value);
            String className = normalizeClassName(str(def.get("className"), field + "className"), classDefs);
            List<String> classNames = new ArrayList<String>();
            if (className != null && !"".equals(className.trim())) {
                classNames.add(className);
            }
            parameter.setClassNames(classNames);
            parameters.add(parameter);
        }
        return parameters;
    }

    private static String str(Object value, String field) {
        return value == null ? null : requireString(value, field);
    }

    private static String requireString(Object value, String field) {
        if (!(value instanceof String text)) throw new IllegalArgumentException(field + ": expected a JSON string; received " + value.getClass().getSimpleName() + "; replace this field with text");
        return text;
    }

    /** Returns the dataset description, class definitions and direct relationship definitions. */
    public static Map<String, String> getDBSchema(Map<String, Object> jsonRule, List<String> classNames) {

        Map<String, String> mapDBSchema =  new HashMap<String, String>();

        String datasetDesc = (String)jsonRule.get("datasetdesc");
        mapDBSchema.put(KEY_DATASET_DESC, datasetDesc);

        List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
        StringBuffer sbMarkDownClassDefs = new StringBuffer();
        for (Map<String, Object> classDef : classDefs) {
        	if (classNames == null || classNames.size() == 0 || classNames.contains(classDef.get("className"))) {
        		sbMarkDownClassDefs.append(generateMarkDownByClassDef(classDef));
                sbMarkDownClassDefs.append("\n");
        	}
        }
        for (Map<String, Object> interfaceDef : OntologyInterfaceRegistry.definitions(jsonRule)) {
            if (classNames == null || classNames.isEmpty() || classNames.contains(interfaceDef.get("name"))) {
                sbMarkDownClassDefs.append(generateMarkDownByInterfaceDef(
                        jsonRule, interfaceDef));
                sbMarkDownClassDefs.append("\n");
            }
        }

        mapDBSchema.put(KEY_CLASS_DEF, sbMarkDownClassDefs.toString());

        //relationship definition
        Map<String, Object> relationship_rule = (Map<String, Object>)jsonRule.get("relationship_rule");
        StringBuffer sbMarkDownRelationship = new StringBuffer();
        sbMarkDownRelationship.append("| source class | target class | relationship type | relationship description |\n");
        sbMarkDownRelationship.append("| ---------- | ---------- | ---------- | -------------------- |\n");
        for (String key : relationship_rule.keySet()) {
            Map<String, String> rel = (Map<String, String>)relationship_rule.get(key);
            if (classNames == null || classNames.size() == 0 || classNames.contains(rel.get("fromclass")) && classNames.contains(rel.get("toclass"))) {
            	sbMarkDownRelationship.append("| ").append(rel.get("fromclass"))
	                .append(" | ").append(rel.get("toclass"))
	                .append(" | ").append(key)
	                .append(" | ").append(rel.get("desc"))
	                .append(" |\n");
            }
        }
        for (Map<String, Object> interfaceDef : OntologyInterfaceRegistry.definitions(jsonRule)) {
            String interfaceName = Objects.toString(interfaceDef.get("name"), "");
            if (classNames != null && !classNames.isEmpty() && !classNames.contains(interfaceName)) continue;
            if (!(interfaceDef.get("relationships") instanceof List<?> relationships)) continue;
            for (Object value : relationships) {
                if (!(value instanceof Map<?, ?> relationship)) continue;
                Map<?, ?> target = relationship.get("target") instanceof Map<?, ?> map ? map : Map.of();
                String interfaceLabel = "Interface:" + interfaceName;
                String targetLabel = Objects.toString(target.get("kind"), "") + ":"
                        + Objects.toString(target.get("name"), "");
                boolean incoming = OntologyInterfaceRegistry.relationshipIncoming(
                        (Map<String, Object>) relationship);
                sbMarkDownRelationship.append("| ").append(incoming ? targetLabel : interfaceLabel)
                        .append(" | ").append(incoming ? interfaceLabel : targetLabel)
                        .append(" | ").append(Objects.toString(relationship.get("name"), ""))
                        .append(" | ").append(Objects.toString(relationship.get("description"),
                                Objects.toString(relationship.get("desc"), "")))
                        .append(" |\n");
            }
        }
        sbMarkDownRelationship.append("\n");

        mapDBSchema.put(KEY_RELATIONSHIP_DEF, sbMarkDownRelationship.toString());

        return mapDBSchema;
    }
    
    public static String generateClassNameMarkDown(Map<String, Object> jsonRule, List<String> classNames) {
    	List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
        StringBuffer sbMarkDownClassDefs = new StringBuffer();
        sbMarkDownClassDefs.append("| class name | description |\n| --- | --- |\n");
        for (Map<String, Object> classDef : classDefs) {
        	if (classNames == null || classNames.size() == 0 || classNames.contains(classDef.get("className"))) {
        		sbMarkDownClassDefs.append("| " + classDef.get("className") + " | " + classDef.get("classDesc") + " |\n");
        	}
        }
        List<Map<String, Object>> interfaces = OntologyInterfaceRegistry.definitions(jsonRule).stream()
                .filter(definition -> classNames == null || classNames.isEmpty()
                        || classNames.contains(definition.get("name")))
                .toList();
        if (!interfaces.isEmpty()) {
            sbMarkDownClassDefs.append("\n#### Interface definitions\n");
            sbMarkDownClassDefs.append("| interface name | description |\n| --- | --- |\n");
            for (Map<String, Object> definition : interfaces) {
                sbMarkDownClassDefs.append("| ").append(definition.get("name")).append(" | ")
                        .append(Objects.toString(definition.get("desc"), "")).append(" |\n");
            }
        }
        return sbMarkDownClassDefs.toString();
    }

    private static String generateMarkDownByInterfaceDef(
            Map<String, Object> jsonRule, Map<String, Object> interfaceDef) {
        String interfaceName = Objects.toString(interfaceDef.get("name"), "");
        StringBuffer markdown = new StringBuffer();
        markdown.append(" - interface name: ").append(interfaceName).append("\n");
        markdown.append("interface description: ").append(Objects.toString(interfaceDef.get("desc"), "")).append("\n");
        markdown.append("| field name | field type | required | field description |\n");
        markdown.append("| ---------- | ---------- | -------- | -------------------- |\n");
        if (interfaceDef.get("attrs") instanceof List<?> attrs) {
            for (Object value : attrs) {
                if (!(value instanceof Map<?, ?> attr)) continue;
                markdown.append("| ").append(attr.get("name"))
                        .append(" | ").append(attr.get("type"))
                        .append(" | ").append(Boolean.TRUE.equals(attr.get("required")))
                        .append(" | ").append(Objects.toString(attr.get("attrDesc"),
                                Objects.toString(attr.get("description"), "")))
                        .append(" |\n");
            }
        }
        if (interfaceDef.get("relationships") instanceof List<?> relationships && !relationships.isEmpty()) {
            markdown.append("\nRelationships:\n");
            markdown.append("| relationship name | direction | target | cardinality | required | relationship description |\n");
            markdown.append("| ----------------- | --------- | ------ | ----------- | -------- | ------------------------ |\n");
            for (Object value : relationships) {
                if (!(value instanceof Map<?, ?> relationship)) continue;
                Map<?, ?> target = relationship.get("target") instanceof Map<?, ?> map ? map : Map.of();
                markdown.append("| ").append(relationship.get("name"))
                        .append(" | ").append(OntologyInterfaceRegistry.relationshipDirection(
                                (Map<String, Object>) relationship))
                        .append(" | ").append(Objects.toString(target.get("kind"), ""))
                        .append(":").append(Objects.toString(target.get("name"), ""))
                        .append(" | ").append(Objects.toString(relationship.get("cardinality"), ""))
                        .append(" | ").append(Boolean.TRUE.equals(relationship.get("required")))
                        .append(" | ").append(Objects.toString(relationship.get("description"),
                                Objects.toString(relationship.get("desc"), "")))
                        .append(" |\n");
            }
        }
        List<Object> implementations = OntologyInterfaceRegistry.implementations(jsonRule, interfaceName)
                .stream().map(value -> value.get("className")).toList();
        if (!implementations.isEmpty()) {
            markdown.append("\nImplementations: ")
                    .append(implementations.stream().map(Object::toString).collect(java.util.stream.Collectors.joining(", ")))
                    .append("\n");
        }
        return markdown.toString();
    }

    private static String generateMarkDownByClassDef(Map<String, Object> classDef) {
    	StringBuffer sbMarkDownClassDefs = new StringBuffer();
    	sbMarkDownClassDefs.append(" - class name: " + classDef.get("className") + "\n");
        sbMarkDownClassDefs.append("class description: " + classDef.get("classDesc") + "\n");
        sbMarkDownClassDefs.append("| field name | field type | primary key | field description |\n");
        sbMarkDownClassDefs.append("| ---------- | ---------- | ---------- | -------------------- |\n");
        List<Map<String, Object>> attrs = (List<Map<String, Object>>)classDef.get("attrs");
        StringBuffer sbMarkDownIndicatorDefs = new StringBuffer();
        String primaryKey = DslUtil.getPrimaryKey(classDef);
        for (Map<String, Object> attr : attrs) {
            Boolean enable = (Boolean)attr.get("enable");
            if(enable == null || enable == true){
                sbMarkDownClassDefs.append("| ").append(attr.get("name"))
                        .append(" | ").append(attr.get("type"))
                        .append(" | ").append(primaryKey.equals(attr.get("name")))
                        .append(" | ").append(attr.get("attrDesc")).append(" |\n");
                if (attr.get("indicators") != null) {
                	List<Map<String, Object>> indicators = (List<Map<String, Object>>)attr.get("indicators");
                	sbMarkDownIndicatorDefs.append("Class \"" + classDef.get("className") + "(" + classDef.get("classDesc") + ")\" time series field " + attr.get("name") + " metric description\n");
                	sbMarkDownIndicatorDefs.append("| metric name | metric description | unit |\n");
                	sbMarkDownIndicatorDefs.append("| ----- | ------- | --- |\n");
                	for (Map<String, Object> indicator : indicators) {
                		sbMarkDownIndicatorDefs.append("| " + indicator.get("name") + " | " + indicator.get("desc") + " | " + indicator.get("unit") + " |\n");
                	}
                }
            }
        }
        return sbMarkDownClassDefs.toString() + "\n" + sbMarkDownIndicatorDefs.toString();
    }

    public static String generateMarkDownByClassName(String className, Map<String, Object> jsonRule) throws Exception {
    	List<Map<String, Object>> classDefs = (List<Map<String, Object>>)jsonRule.get("classDef");
    	Map<String, Object> def = null;
    	for (Map<String, Object> classDef : classDefs) {
    		if (className.trim().equals(classDef.get("className"))) {
                def = classDef;
                break;
            }
    	}
    	if (def != null) {
    		return generateMarkDownByClassDef(def);
    	}
        Map<String, Object> interfaceDef = OntologyInterfaceRegistry.definition(jsonRule, className.trim());
        if (interfaceDef != null) {
            return generateMarkDownByInterfaceDef(jsonRule, interfaceDef);
        }
        return "Object class `" + className + "` does not exist";
    }
}
