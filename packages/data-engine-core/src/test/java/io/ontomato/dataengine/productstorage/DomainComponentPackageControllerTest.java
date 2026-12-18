package io.ontomato.dataengine.productstorage;

import static org.junit.jupiter.api.Assertions.*;
import static org.mockito.ArgumentMatchers.*;
import static org.mockito.Mockito.*;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.multipart;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.*;

import com.fasterxml.jackson.databind.ObjectMapper;
import io.ontomato.dataengine.config.BaseControllerAdvice;
import io.ontomato.dataengine.config.PlatformRefusalException;
import io.ontomato.dataengine.controller.PreviewExecutionErrors;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.DomainComponentPackageService.*;
import io.ontomato.dataengine.productstorage.ProductStorageTypes.*;
import io.ontomato.dataengine.service.PreviewExecution;
import io.ontomato.dataengine.service.QueryGrantService;
import io.ontomato.dataengine.service.WorkbenchServiceAuthentication;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.identity.SaTokenIdentityService;
import java.nio.charset.StandardCharsets;
import java.util.List;
import java.util.Map;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.mock.web.MockMultipartFile;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.setup.MockMvcBuilders;

class DomainComponentPackageControllerTest {
    private static final String SERVICE_HEADER = WorkbenchServiceAuthentication.HEADER;
    private static final String SERVICE_TOKEN = "test-service";
    private static final String DIGEST = "a".repeat(64);
    private final ObjectMapper json = new ObjectMapper();
    private final SaTokenIdentityService identity = mock(SaTokenIdentityService.class);
    private final AuthorizationService authorization = mock(AuthorizationService.class);
    private final DomainComponentPackageService service = mock(DomainComponentPackageService.class);
    private final MockMvc http = MockMvcBuilders.standaloneSetup(
                    new DomainComponentPackageController(new WorkbenchServiceAuthentication(SERVICE_TOKEN),
                            identity, authorization, service, json, null))
            .setControllerAdvice(new PreviewExecutionErrors(), new BaseControllerAdvice())
            .build();

    private SubjectContext stubActor(String domainId, String userId) {
        var user = mock(User.class);
        when(user.getId()).thenReturn(userId);
        when(user.getDomainId()).thenReturn(domainId);
        when(user.isEnable()).thenReturn(true);
        when(identity.getCurrentUser()).thenReturn(user);
        when(identity.workbenchSubjectId(user)).thenReturn(userId);
        var subject = new SubjectContext(new VerifiedIdentity(domainId, userId, CredentialLimit.UNRESTRICTED),
                null, Map.of(), Set.of(), Set.of());
        when(authorization.resolveSubject(any())).thenReturn(subject);
        return subject;
    }

    @Test
    void allRoutesRequireServiceTokenAndActiveSameDomainUser() throws Exception {
        for (String route : List.of("prepare", "delete", "resolve", "asset")) {
            http.perform(post("/internal/product-storage/component-packages/" + route)
                            .contentType(MediaType.APPLICATION_JSON).content("{}"))
                    .andExpect(status().isForbidden());
        }
        http.perform(multipart("/internal/product-storage/component-packages/save"))
                .andExpect(status().isForbidden());
        verifyNoInteractions(identity, service);

        // With service token but no user -> 401
        http.perform(post("/internal/product-storage/component-packages/prepare")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"domainId\":\"d1\",\"name\":\"charts\",\"operation\":\"install\"}"))
                .andExpect(status().isUnauthorized())
                .andExpect(jsonPath("$.code").value("UNAUTHORIZED"));

        // With query runtime grant -> 401
        stubActor("d1", "u1");
        http.perform(post("/internal/product-storage/component-packages/resolve")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .requestAttr(QueryGrantService.ATTRIBUTE, "grant")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"domainId\":\"d1\",\"componentIds\":[\"domain-package:charts:Pie\"]}"))
                .andExpect(status().isUnauthorized());

        // Cross-domain request -> 403
        http.perform(post("/internal/product-storage/component-packages/prepare")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"domainId\":\"d2\",\"name\":\"charts\",\"operation\":\"install\"}"))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("FORBIDDEN"));
        verifyNoInteractions(service);
    }

    @Test
    void previewBlocksWriteRoutesWhileAllowingReads() throws Exception {
        var subject = stubActor("d1", "u1");
        http.perform(multipart("/internal/product-storage/component-packages/save")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .header(PreviewExecution.HEADER, "preview"))
                .andExpect(status().isUnprocessableEntity())
                .andExpect(jsonPath("$.code").value(PreviewExecution.WRITE_CODE));

        http.perform(post("/internal/product-storage/component-packages/delete")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .header(PreviewExecution.HEADER, "preview")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"domainId\":\"d1\",\"name\":\"charts\",\"expectedDigest\":\"" + DIGEST + "\"}"))
                .andExpect(status().isUnprocessableEntity())
                .andExpect(jsonPath("$.code").value(PreviewExecution.WRITE_CODE));

        when(service.asset(any(), eq(subject))).thenReturn(
                new AssetBytes("export default {};".getBytes(StandardCharsets.UTF_8),
                        MediaType.parseMediaType("text/javascript;charset=UTF-8")));
        http.perform(post("/internal/product-storage/component-packages/asset")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .header(PreviewExecution.HEADER, "preview")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"domainId\":\"d1\",\"componentId\":\"domain-package:charts:Pie\",\"digest\":\"" + DIGEST + "\",\"path\":\"dist/pie.js\"}"))
                .andExpect(status().isOk())
                .andExpect(header().string(HttpHeaders.CACHE_CONTROL, "private, no-store"))
                .andExpect(header().string("X-Content-Type-Options", "nosniff"))
                .andExpect(content().contentType("text/javascript;charset=UTF-8"))
                .andExpect(content().bytes("export default {};".getBytes(StandardCharsets.UTF_8)));
    }

    @Test
    void saveReturnsTheStructuredPublicationRefusal() throws Exception {
        var subject = stubActor("d1", "u1");
        when(service.save(any(), any(), eq(subject))).thenThrow(new PlatformRefusalException(
            HttpStatus.FORBIDDEN, "MANAGEMENT_FORBIDDEN", "Policy change required",
            Map.of("operation", "authorization.policies.change", "operationLabel", "Change policies")));

        http.perform(multipart("/internal/product-storage/component-packages/save")
                        .file(new MockMultipartFile("metadata", "metadata.json", "application/json",
                            "{\"domainId\":\"d1\"}".getBytes(StandardCharsets.UTF_8)))
                        .file(new MockMultipartFile("files", "dist/index.js", "text/javascript", new byte[0]))
                        .header(SERVICE_HEADER, SERVICE_TOKEN))
                .andExpect(status().isForbidden())
                .andExpect(jsonPath("$.code").value("MANAGEMENT_FORBIDDEN"))
                .andExpect(jsonPath("$.message").value("Policy change required"))
                .andExpect(jsonPath("$.params.operation").value("authorization.policies.change"))
                .andExpect(jsonPath("$.params.operationLabel").value("Change policies"));
    }

    @Test
    void multipartSaveReadsJsonBlobMetadataAndPreservesRelativeFilePaths() throws Exception {
        var subject = stubActor("d1", "u1");
        String metadataJson = """
                {
                  "domainId":"d1",
                  "expectedDigest":null,
                  "release":{
                    "name":"charts","version":"1.0.0","author":"Team","digest":"%s",
                    "entries":{"charts":"dist/index.js"},
                    "components":[{"componentId":"charts:Pie","module":"charts","exportName":"Pie","meaning":"Pie chart"}]
                  },
                  "memberFiles":{"domain-package:charts:Pie":["dist/index.js","assets/icon.svg"]},
                  "publicationAccess":{"kind":"domain"}
                }
                """.formatted(DIGEST);
        var metadataPart = new MockMultipartFile("metadata", "metadata.json", "application/json",
                metadataJson.getBytes(StandardCharsets.UTF_8));

        when(service.save(any(), any(), eq(subject))).thenAnswer(call -> {
            SaveMetadata meta = call.getArgument(0);
            Map<String, byte[]> files = call.getArgument(1);
            assertEquals("d1", meta.domainId());
            assertNull(meta.expectedDigest());
            assertEquals("domain", meta.publicationAccess().kind());
            assertEquals(Set.of("dist/index.js", "assets/icon.svg"), files.keySet());
            assertArrayEquals("export const Pie = {};".getBytes(StandardCharsets.UTF_8), files.get("dist/index.js"));
            return new PackageSummary("charts", "1.0.0", DIGEST, List.of("domain-package:charts:Pie"));
        });

        // Native application/json Blob multipart part succeeds
        http.perform(multipart("/internal/product-storage/component-packages/save")
                        .file(metadataPart)
                        .file(new MockMultipartFile("files", "dist/index.js", "text/javascript", "export const Pie = {};".getBytes(StandardCharsets.UTF_8)))
                        .file(new MockMultipartFile("files", "assets/icon.svg", "image/svg+xml", "<svg/>".getBytes(StandardCharsets.UTF_8)))
                        .header(SERVICE_HEADER, SERVICE_TOKEN))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.name").value("charts"))
                .andExpect(jsonPath("$.version").value("1.0.0"))
                .andExpect(jsonPath("$.digest").value(DIGEST))
                .andExpect(jsonPath("$.componentIds[0]").value("domain-package:charts:Pie"));

        // Plain text form field for metadata is rejected (no text compatibility branch)
        http.perform(multipart("/internal/product-storage/component-packages/save")
                        .file(new MockMultipartFile("files", "dist/index.js", "text/javascript", "export const Pie = {};".getBytes(StandardCharsets.UTF_8)))
                        .param("metadata", metadataJson)
                        .header(SERVICE_HEADER, SERVICE_TOKEN))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("INVALID_REQUEST"));

        // Traversal filename rejected before reaching service
        http.perform(multipart("/internal/product-storage/component-packages/save")
                        .file(metadataPart)
                        .file(new MockMultipartFile("files", "../evil.js", "text/javascript", "x".getBytes(StandardCharsets.UTF_8)))
                        .header(SERVICE_HEADER, SERVICE_TOKEN))
                .andExpect(status().isBadRequest())
                .andExpect(jsonPath("$.code").value("COMPONENT_PACKAGE_INVALID"));
    }

    @Test
    void deleteReturnsNoContentOrStructuredObjectInUseConflict() throws Exception {
        var subject = stubActor("d1", "u1");
        doNothing().when(service).delete(new DomainComponentPackageService.DeleteInput("d1", "charts", DIGEST), subject);
        http.perform(post("/internal/product-storage/component-packages/delete")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"domainId\":\"d1\",\"name\":\"charts\",\"expectedDigest\":\"" + DIGEST + "\"}"))
                .andExpect(status().isNoContent());

        var usedBy = new UsedBy(List.of(), List.of(),
                List.of(new ProductUse("d1", "panel-1", "Sales Panel", false)),
                List.of(), List.of(), List.of(), List.of(), new HiddenCounts(1, 2, 0, 0));
        doThrow(new Failure(HttpStatus.CONFLICT, "OBJECT_IN_USE", "In use", usedBy))
                .when(service).delete(new DomainComponentPackageService.DeleteInput("d1", "geo", DIGEST), subject);
        http.perform(post("/internal/product-storage/component-packages/delete")
                        .header(SERVICE_HEADER, SERVICE_TOKEN)
                        .contentType(MediaType.APPLICATION_JSON)
                        .content("{\"domainId\":\"d1\",\"name\":\"geo\",\"expectedDigest\":\"" + DIGEST + "\"}"))
                .andExpect(status().isConflict())
                .andExpect(jsonPath("$.code").value("OBJECT_IN_USE"))
                .andExpect(jsonPath("$.usedBy.panels[0].id").value("panel-1"))
                .andExpect(jsonPath("$.usedBy.hiddenCounts.panels").value(1))
                .andExpect(jsonPath("$.usedBy.hiddenCounts.projections").value(2));
    }
}
