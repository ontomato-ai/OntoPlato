package io.ontomato.dataengine.service;

import io.ontomato.dataengine.dataAdapter.DataSourceRouter;
import io.ontomato.dataengine.episteme.EpistemeSchema;
import java.util.Map;
import java.util.Locale;
import org.springframework.http.HttpStatus;
import org.springframework.web.server.ResponseStatusException;

/** A presentation filter, independent of storage routing and authorization. */
public enum OntologyModelLayer {
    ALL, BUSINESS, KNOWLEDGE;

    public static OntologyModelLayer from(Map<String, Object> parameters) {
        Object value = parameters.get("modelLayer");
        if (value == null || "all".equals(value)) return ALL;
        if ("business".equals(value)) return BUSINESS;
        if ("knowledge".equals(value)) return KNOWLEDGE;
        throw new ResponseStatusException(HttpStatus.BAD_REQUEST, "Unknown ontology model layer");
    }

    public static OntologyModelLayer forClass(String className) {
        String key = DataSourceRouter.key(className);
        return key != null && EpistemeSchema.TABLES.containsKey(key) ? KNOWLEDGE : BUSINESS;
    }

    public String id() {
        return name().toLowerCase(Locale.ROOT);
    }

    public boolean includes(String className) {
        if (this == ALL) return true;
        return this == forClass(className);
    }

    /** Cross-layer relationships remain available in the complete model. */
    public boolean includes(OntologyModelService.RelationshipView relationship) {
        return includes(relationship.fromclass()) && includes(relationship.toclass());
    }
}
