package io.ontomato.dataengine.controller.sys;

import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;
import io.ontomato.dataengine.service.authorization.ManagementOperations;
import io.ontomato.dataengine.util.SystemUtils;
import java.util.List;
import org.springframework.stereotype.Component;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

@RestController
public class TestAbc {
    private static final String HELLO_READ = "diagnostics.hello.read";
    private static final String ERROR_READ = "diagnostics.error.read";

    @Component
    static final class Operations implements ManagementOperations.Contributor {
        @Override
        public List<ManagementOperations.Operation> managementOperations() {
            return List.of(
                    new ManagementOperations.Operation(HELLO_READ, "Read connectivity diagnostics", ManagementOperations.Access.READ),
                    new ManagementOperations.Operation(ERROR_READ, "Read error diagnostics", ManagementOperations.Access.READ));
        }
    }

    @ManagementEndpoint(value = HELLO_READ, systemAdministrator = true)
    @GetMapping("/say/hello")
    public String getMethodName() {
        User user = SystemUtils.getCurUser();
        return (user == null ? "Hello" : user.getLoginCode()) + System.currentTimeMillis();
    }

    @ManagementEndpoint(value = ERROR_READ, systemAdministrator = true)
    @GetMapping("/say/error")
    public R<Object> error() {
        if (2 % 2 == 0) {
            throw new RuntimeException("999999");
        }
        return R.of(1);
    }
}
