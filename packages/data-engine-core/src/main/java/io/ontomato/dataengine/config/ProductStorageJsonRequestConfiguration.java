package io.ontomato.dataengine.config;

import com.fasterxml.jackson.core.StreamReadConstraints;
import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.BatchInput;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.MigrationInput;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.UpsertInput;
import java.lang.reflect.Type;
import java.util.List;
import org.springframework.context.annotation.Configuration;
import org.springframework.http.MediaType;
import org.springframework.http.converter.HttpMessageConverter;
import org.springframework.http.converter.json.MappingJackson2HttpMessageConverter;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

/**
 * Keeps Base64 skill package JSON limits local to internal product storage write envelopes
 * while preserving default Jackson string limits for ordinary JSON requests.
 */
@Configuration
public class ProductStorageJsonRequestConfiguration implements WebMvcConfigurer {
    @Override
    public void extendMessageConverters(List<HttpMessageConverter<?>> converters) {
        for (var converter : List.copyOf(converters)) {
            if (converter instanceof MappingJackson2HttpMessageConverter json
                    && !(converter instanceof ActionJsonRequestConfiguration.ActionRequestConverter)) {
                converters.add(0, new ProductStorageRequestConverter(json.getObjectMapper()));
                return;
            }
        }
    }

    public static class ProductStorageRequestConverter extends MappingJackson2HttpMessageConverter {
        public ProductStorageRequestConverter(ObjectMapper mapper) {
            super(productStorageMapper(mapper));
        }

        private static ObjectMapper productStorageMapper(ObjectMapper mapper) {
            var copy = mapper.copy();
            // A 20 MiB single binary file becomes ~26.7 MiB of Base64; allow 32 MiB strings and 64 MiB batch envelopes.
            copy.getFactory().setStreamReadConstraints(StreamReadConstraints.builder()
                    .maxStringLength(32 * 1024 * 1024)
                    .maxDocumentLength(64L * 1024 * 1024)
                    .build());
            return copy;
        }

        private static boolean isSupportedType(Type type) {
            return type == UpsertInput.class || type == BatchInput.class || type == MigrationInput.class;
        }

        @Override
        public boolean canRead(Class<?> type, MediaType mediaType) {
            return isSupportedType(type) && super.canRead(type, mediaType);
        }

        @Override
        public boolean canRead(Type type, Class<?> contextClass, MediaType mediaType) {
            return isSupportedType(type) && super.canRead(type, contextClass, mediaType);
        }

        @Override
        public boolean canWrite(Class<?> type, MediaType mediaType) {
            return false;
        }

        @Override
        public boolean canWrite(Type type, Class<?> clazz, MediaType mediaType) {
            return false;
        }
    }
}
