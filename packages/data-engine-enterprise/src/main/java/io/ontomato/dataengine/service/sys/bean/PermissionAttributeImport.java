package io.ontomato.dataengine.service.sys.bean;

import java.util.List;
import java.util.Map;

/** One member's custom permission attributes to save: only the given keys are replaced. */
public record PermissionAttributeImport(String userId, Map<String, List<String>> attributes) {}
