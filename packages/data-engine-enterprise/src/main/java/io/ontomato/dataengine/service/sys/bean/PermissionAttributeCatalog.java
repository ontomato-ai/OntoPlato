package io.ontomato.dataengine.service.sys.bean;

import java.util.List;

/**
 * The parameters a row condition can reference in one domain: the fixed account profile fields and the custom
 * attribute names saved in the domain.
 */
public record PermissionAttributeCatalog(List<Parameter> account, List<Parameter> custom, List<Parameter> org) {

    /**
     * One parameter: its name, the reference text to write in a condition value (for example
     * {@code {{account.userName}}}) and its value type, {@code string} for an account field and {@code array}
     * for a custom attribute.
     */
    public record Parameter(String name, String reference, String type) {}
}
