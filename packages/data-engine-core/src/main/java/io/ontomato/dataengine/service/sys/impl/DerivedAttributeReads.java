package io.ontomato.dataengine.service.sys.impl;

import java.util.HashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Supplier;

/**
 * The source class reads of one permission computation. Several rules of one computation may reference the same
 * derived attribute for the same members; each such read happens once. A new instance per computation: nothing is
 * reused across computations or requests, so a changed source record applies to the next one.
 */
public final class DerivedAttributeReads {

    private final Map<List<Object>, Map<String, List<String>>> reads = new HashMap<>();

    Map<String, List<String>> read(List<Object> key, Supplier<Map<String, List<String>>> read) {
        return reads.computeIfAbsent(key, ignored -> read.get());
    }
}
