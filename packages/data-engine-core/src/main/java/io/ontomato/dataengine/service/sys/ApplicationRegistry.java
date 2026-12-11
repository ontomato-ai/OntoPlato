package io.ontomato.dataengine.service.sys;

import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.ObjectReader;
import com.fasterxml.jackson.databind.json.JsonMapper;
import io.ontomato.dataengine.applications.ApplicationCatalog.Declaration;
import io.ontomato.dataengine.applications.ApplicationPanelUse;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Service;

/** Built-in application presentation. */
@Service
public class ApplicationRegistry {
    private static final ObjectReader EXTENSIONS = JsonMapper.builder()
            .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .disable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES)
            .build().readerFor(BuiltinExtension.class);

    private record BuiltinExtension(Map<String, String> names, Map<String, String> descriptions,
                                    List<ApplicationPanelUse> panelUses) {}

    public Declaration extendBuiltinDeclaration(String applicationId, Declaration declaration) {
        var extension = builtinExtension(applicationId);
        if (extension == null) return declaration;
        var names = new LinkedHashMap<>(declaration.names());
        names.putAll(extension.names());
        var descriptions = new LinkedHashMap<>(declaration.descriptions());
        descriptions.putAll(extension.descriptions());
        var uses = new ArrayList<>(declaration.panelUses());
        if (extension.panelUses() != null) uses.addAll(extension.panelUses());
        return new Declaration(names, descriptions, declaration.icon(), declaration.groups(),
                declaration.includePlatformAgentsInChat(), uses);
    }

    private static BuiltinExtension builtinExtension(String applicationId) {
        var resource = new ClassPathResource("application-permissions/" + applicationId + ".json");
        if (!resource.exists()) return null;
        try (var input = resource.getInputStream()) {
            return EXTENSIONS.readValue(input);
        } catch (IOException error) {
            throw new UncheckedIOException(error);
        }
    }

}
