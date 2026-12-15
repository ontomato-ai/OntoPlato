package io.ontomato.dataengine.config;

import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.controller.ActionController.JsonExecutionRequest;
import java.lang.reflect.Type;
import java.util.List;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.MediaType;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/** Keeps large Action parameter limits local to their envelope; ordinary JSON requests retain their defaults. */
@Configuration
public class ActionJsonRequestConfiguration implements WebMvcConfigurer {
    @Override public void extendMessageConverters(List<HttpMessageConverter<?>> converters) {
        for (var converter : List.copyOf(converters)) {
            if (converter instanceof MappingJackson2HttpMessageConverter json) {
                converters.add(0, new ActionRequestConverter(json.getObjectMapper()));
                return;
            }
        }
    }

    public static class ActionRequestConverter extends MappingJackson2HttpMessageConverter {
        public ActionRequestConverter(ObjectMapper mapper) {
            super(actionMapper(mapper));
        }

        private static ObjectMapper actionMapper(ObjectMapper mapper) {
            var copy = mapper.copy();
            // A 256 MiB document expands to about 342 MiB of Base64; leave room for its bounded metadata.
            copy.getFactory().setStreamReadConstraints(StreamReadConstraints.builder()
                .maxStringLength(348 * 1024 * 1024).maxDocumentLength(350L * 1024 * 1024).build());
            return copy;
        }

        @Override public boolean canRead(Class<?> type, MediaType mediaType) {
            return type == JsonExecutionRequest.class && super.canRead(type, mediaType);
        }

        @Override public boolean canRead(Type type, Class<?> contextClass, MediaType mediaType) {
            return type == JsonExecutionRequest.class && super.canRead(type, contextClass, mediaType);
        }

        @Override public boolean canWrite(Class<?> type, MediaType mediaType) { return false; }
        @Override public boolean canWrite(Type type, Class<?> clazz, MediaType mediaType) { return false; }
    }
}
