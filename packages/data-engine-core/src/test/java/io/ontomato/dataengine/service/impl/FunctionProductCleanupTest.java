package io.ontomato.dataengine.service.impl;

import static org.mockito.Mockito.*;

import io.ontomato.dataengine.bean.function.Function;
import io.ontomato.dataengine.dao.FunctionDao;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences;
import io.ontomato.dataengine.productstorage.CoreAssetProductReferences.Asset;
import org.junit.jupiter.api.Test;
import org.springframework.test.util.ReflectionTestUtils;

class FunctionProductCleanupTest {
    @Test
    void retainsReferencedReadAndWriteFunctionsAndDeletesUnreferencedFunctions() {
        var service = new FunctionServiceImpl();
        var dao = mock(FunctionDao.class);
        var references = mock(CoreAssetProductReferences.class);
        ReflectionTestUtils.setField(service, "functionDao", dao);
        ReflectionTestUtils.setField(service, "productReferences", references);
        for (String operation : new String[]{Function.OPERATION_READ, Function.OPERATION_WRITE}) {
            var function = new Function();
            function.setId("fn-" + operation);
            function.setDomainId("domain");
            function.setOperation(operation);
            when(references.isReferenced("domain", Asset.FUNCTION, function.getId())).thenReturn(true, false);

            service.deleteExpiredUnreferencedFunction(function);
            verify(dao, never()).delete(function.getId());
            service.deleteExpiredUnreferencedFunction(function);
            verify(dao).delete(function.getId());
        }
    }
}
