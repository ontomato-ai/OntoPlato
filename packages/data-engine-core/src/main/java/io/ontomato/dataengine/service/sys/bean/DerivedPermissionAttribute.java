package io.ontomato.dataengine.service.sys.bean;

import java.util.List;

/** A member's values of one derived user attribute, with where they are read from. */
public record DerivedPermissionAttribute(PermissionAttributeSource source, List<String> values) {}
