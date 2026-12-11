package io.ontomato.dataengine.applications;

import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.put;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import java.util.List;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;

final class PanelSourceRequests {
    private static final ObjectMapper JSON = new ObjectMapper();

    private PanelSourceRequests() {}

    static ResultActions prepare(MockMvc mvc, String id, boolean create, String registration) throws Exception {
        return mvc.perform(post(path(id)).param("create", String.valueOf(create))
            .header(WorkbenchServiceAuthentication.HEADER, "test-service")
            .contentType("application/json").content(registration));
    }

    static ResultActions publish(MockMvc mvc, String id, boolean create, String registration) throws Exception {
        var preparation = prepare(mvc, id, create, registration);
        var response = preparation.andReturn().getResponse();
        if (response.getStatus() != 200) return preparation;
        var references = JSON.readTree(response.getContentAsString()).at("/data/references");
        var commit = java.util.Map.of("registration", JSON.readTree(registration),
            "validation", java.util.Map.of("references", references, "candidates", List.of()));
        return mvc.perform(put(path(id)).param("create", String.valueOf(create))
            .header(WorkbenchServiceAuthentication.HEADER, "test-service")
            .contentType("application/json").content(JSON.writeValueAsString(commit)));
    }

    private static String path(String id) {
        return "/internal/platform/applications/" + id + "/source-publication";
    }
}
