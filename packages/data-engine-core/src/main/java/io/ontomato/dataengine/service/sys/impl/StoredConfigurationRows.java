package io.ontomato.dataengine.service.sys.impl;

import io.ontomato.dataengine.core.exception.ServiceException;
import io.ontomato.dataengine.service.OwnerFieldRefusal;
import io.ontomato.dataengine.service.OwnerRefusal;
import java.util.List;
import java.util.function.Consumer;
import org.springframework.dao.DataIntegrityViolationException;

final class StoredConfigurationRows {
    private StoredConfigurationRows() {}

    static <T> void forEach(List<T> rows, Consumer<T> handle) {
        for (int index = 0; index < rows.size(); index++) {
            try {
                handle.accept(rows.get(index));
            } catch (ServiceException | OwnerRefusal | DataIntegrityViolationException refusal) {
                throw new OwnerFieldRefusal("DOMAIN_CONFIG_ROW_INVALID", "/rows/" + index,
                        "invalid_object", refusal.getMessage());
            }
        }
    }
}
