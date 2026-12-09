package io.ontomato.dataengine.service.sys.bean;

import java.util.List;

/**
 * The parameters a row condition can reference in one domain: the fixed account profile fields, the custom
 * attribute names saved in the domain, the organization scopes, and the attributes derived from an ontology class.
 */
public record PermissionAttributeCatalog(
        List<Parameter> account, List<Parameter> custom, List<Parameter> org, List<Parameter> derived) {

    /**
     * One parameter: its name, the reference text to write in a condition value (for example
     * {@code {{account.userName}}}), its value type ({@code string} for an account field, {@code array} for a
     * custom or derived attribute) and, for a derived attribute only, where its values are read from.
     */
    public record Parameter(String name, String reference, String type, PermissionAttributeSource source) {
        public Parameter(String name, String reference, String type) {
            this(name, reference, type, null);
        }
    }
}
