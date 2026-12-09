package io.ontomato.dataengine.fusion;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;
import io.ontomato.dataengine.service.authorization.ManagementEndpoint;

/**
 * Fusion extension: proves the platform can host additive endpoints without
 * rebuilding the data engine. It carries no business logic and no data.
 */
@RestController
@RequestMapping("/platform/fusion")
public class FusionPingController {

    @ManagementEndpoint("members.read")
    @GetMapping("/ping")
    public Map<String, Object> ping() {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("ok", true);
        body.put("component", "data-engine");
        body.put("asOf", Instant.now().toString());
        return body;
    }
}