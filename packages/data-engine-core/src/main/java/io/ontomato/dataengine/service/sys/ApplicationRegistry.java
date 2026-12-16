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
import java.util.List;
import org.springframework.core.io.ClassPathResource;
import org.springframework.stereotype.Service;

/** Built-in application entry extensions. Application names and descriptions live solely in applications/*.json. */
@Service
public class ApplicationRegistry {
    private static final ObjectReader EXTENSIONS = JsonMapper.builder()
            .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .disable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES)
            .build().readerFor(BuiltinExtension.class);

    private record BuiltinExtension(List<ApplicationPanelUse> panelUses) {}

    public Declaration extendBuiltinDeclaration(String applicationId, Declaration declaration) {
        var extension = builtinExtension(applicationId);
        if (extension == null || extension.panelUses() == null || extension.panelUses().isEmpty()) return declaration;
        var uses = new ArrayList<>(declaration.panelUses());
        uses.addAll(extension.panelUses());
        return new Declaration(declaration.names(), declaration.descriptions(), declaration.icon(), declaration.groups(),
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
