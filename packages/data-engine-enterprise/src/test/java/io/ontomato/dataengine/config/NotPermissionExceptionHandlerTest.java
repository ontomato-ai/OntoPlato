package io.ontomato.dataengine.config;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import org.junit.jupiter.api.Test;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;

import cn.dev33.satoken.exception.NotPermissionException;

class NotPermissionExceptionHandlerTest {

    @Test
    void permissionFailureReturns403WhileGenericFailureStays200() throws Exception {
        MockMvc mvc = MockMvcBuilders.standaloneSetup(new Probe())
                .setControllerAdvice(new EnterpriseAuthExceptionHandler(), new BaseControllerAdvice())
                .build();

        mvc.perform(get("/denied"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.code").value(403))
                .andExpect(jsonPath("$.message").value("You do not have permission for this operation."));

        mvc.perform(get("/other"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.success").value(false))
                .andExpect(jsonPath("$.code").value(200));
    }

    @RestController
    static class Probe {
        @GetMapping("/denied")
        void denied() {
            throw new NotPermissionException("denied-marker");
        }

        @GetMapping("/other")
        void other() {
            throw new IllegalStateException("other-marker");
        }
    }
}
