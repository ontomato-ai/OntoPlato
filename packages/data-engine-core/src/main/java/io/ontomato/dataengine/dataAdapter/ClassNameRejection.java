package io.ontomato.dataengine.dataAdapter;

import java.util.List;

/**
 * Why a data source refuses a new object class name: a language-pack key and the values for its {@code %s}
 * placeholders. The ontology model owner words it in the requester's language, so the message must say which
 * form this domain expects.
 */
public record ClassNameRejection(String messageKey, List<String> values) {

	/** The default rule's refusal: the name must be a plain identifier. */
	public static final ClassNameRejection IDENTIFIER = new ClassNameRejection("Admin.class.formatError", List.of());
}
