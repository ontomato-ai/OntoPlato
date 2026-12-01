package io.ontomato.dataengine.service.sys;

import com.fasterxml.jackson.core.StreamReadFeature;
import com.fasterxml.jackson.databind.DeserializationFeature;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectReader;
import com.fasterxml.jackson.databind.json.JsonMapper;
import io.ontomato.dataengine.applications.ApplicationPanelUse;
import java.io.IOException;
import java.io.UncheckedIOException;
import java.util.List;
import org.springframework.core.io.ClassPathResource;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.stereotype.Service;

/** Enterprise built-in application presentation. */
@Service
public class ApplicationRegistry {
    private static final ObjectReader EXTENSIONS = JsonMapper.builder()
            .enable(StreamReadFeature.STRICT_DUPLICATE_DETECTION)
            .enable(DeserializationFeature.FAIL_ON_TRAILING_TOKENS)
            .disable(DeserializationFeature.FAIL_ON_UNKNOWN_PROPERTIES)
            .build().readerFor(BuiltinExtension.class);

    private record BuiltinExtension(JsonNode names, JsonNode descriptions, List<ApplicationPanelUse> panelUses) {}

    private final JdbcTemplate jdbc;

    public ApplicationRegistry(JdbcTemplate jdbc) {
        this.jdbc = jdbc;
    }

    public void applyBuiltinPresentation(String applicationId) {
        var extension = builtinExtension(applicationId);
        if (extension != null) {
            jdbc.update("UPDATE sys_application SET names=names || ?::jsonb,descriptions=descriptions || ?::jsonb WHERE id=?",
                    extension.names().toString(), extension.descriptions().toString(), applicationId);
        }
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

    /** Enterprise entries contributed to a built-in application in the public catalogue. */
    public List<ApplicationPanelUse> builtinEntries(String applicationId) {
        var extension = builtinExtension(applicationId);
        return extension == null || extension.panelUses() == null ? List.of() : extension.panelUses();
    }

}
