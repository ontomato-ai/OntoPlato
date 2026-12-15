package io.ontomato.dataengine.productstorage;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.verifyNoInteractions;
import static org.mockito.Mockito.when;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.DeleteInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.Failure;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.GetInput;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.GetResult;
import io.ontomato.dataengine.productstorage.PlatformComponentPackageService.ListResult;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.HiddenCounts;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.ProductUse;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.UsedBy;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import java.util.List;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class PlatformComponentPackageControllerTest {
    private static final String SERVICE_HEADER = WorkbenchServiceAuthentication.HEADER;
    private static final String SERVICE_TOKEN = "test-service";
    private static final String BASE = "/internal/product-storage/platform-component-packages";
    private static final String DIGEST = "a".repeat(64);

    private final ObjectMapper json = new ObjectMapper();
    private final PlatformComponentPackageService service = mock(PlatformComponentPackageService.class);
    private final MockMvc http = MockMvcBuilders.standaloneSetup(
            new PlatformComponentPackageController(new WorkbenchServiceAuthentication(SERVICE_TOKEN), service))
            .build();

    @Test
    void allRoutesRequireServiceToken() throws Exception {
        for (String route : List.of("/list", "/get", "/save", "/delete")) {
            http.perform(post(BASE + route).contentType(MediaType.APPLICATION_JSON).content("{}"))
                    .andExpect(status().isForbidden());
        }
        verifyNoInteractions(service);
    }

    @Test
    void listAndGetReturnExplicitReleasePayload() throws Exception {
        var release = json.readTree("""
                {"name":"chora","version":"1.0.0","author":"Team","digest":"%s",
                 "entries":{"chora":"dist/index.mjs"},
                 "components":[{"componentId":"chora:Card","module":"chora","exportName":"Card","meaning":"Card"}]}
                """.formatted(DIGEST));
        when(service.list()).thenReturn(new ListResult(List.of(release)));
        when(service.get(new GetInput("chora"))).thenReturn(new GetResult(release));
        when(service.get(new GetInput("missing"))).thenReturn(new GetResult(null));

        http.perform(post(BASE + "/list")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.releases[0].name").value("chora"))
                .andExpect(jsonPath("$.releases[0].digest").value(DIGEST));

        http.perform(post(BASE + "/get")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\":\"chora\"}"))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.release.name").value("chora"));

        http.perform(post(BASE + "/get")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\":\"missing\"}"))
                .andExpect(status().isOk())
                .andExpect(content().json("{\"release\":null}", true));
    }

    @Test
    void saveAndDeleteMapFailuresAndMalformedJson() throws Exception {
        var usedBy = new UsedBy(List.of(), List.of(), List.of(),
                List.of(new ProductUse("dom-a", "proj-1", "Chart", false)),
                List.of(), List.of(), List.of(), HiddenCounts.ZERO);
        when(service.save(any())).thenThrow(new Failure(
                HttpStatus.CONFLICT, "OBJECT_IN_USE", "Still in use", usedBy));

        http.perform(post(BASE + "/save")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"expectedDigest\":null,\"release\":{}}"))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("OBJECT_IN_USE"))
                .andExpect(jsonPath("$.usedBy.projections[0].id").value("proj-1"));

        http.perform(post(BASE + "/delete")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\":\"chora\",\"expectedDigest\":\"" + DIGEST + "\"}"))
                .andExpect(status().isNoContent());
        verify(service).delete(new DeleteInput("chora", DIGEST));

        doThrow(PlatformComponentPackageService.packageNotFound("chora")).when(service).delete(any());
        http.perform(post(BASE + "/delete")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"name\":\"chora\",\"expectedDigest\":\"" + DIGEST + "\"}"))
                .andExpect(status().isNotFound())
                .andExpect(jsonPath("$.code").value("COMPONENT_PACKAGE_NOT_FOUND"));

        http.perform(post(BASE + "/get")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{broken"))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("INVALID_REQUEST"));
    }
}
