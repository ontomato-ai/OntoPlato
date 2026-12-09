package io.ontomato.dataengine.service.sys.panel;

import com.alibaba.fastjson2.JSONObject;
import com.fasterxml.jackson.databind.ObjectMapper;
import java.io.File;
import java.io.IOException;

/**
 * Writes governance forms these tests render into the directory GOVERNANCE_FORM_CONTRACT_OUTPUT names, so the
 * workbench's governance-form wire test checks them against the shared panel form contract (CI sets the variable).
 */
public final class GovernanceFormContractOutput {
    private GovernanceFormContractOutput() {}

    public static void write(String name, JSONObject form) throws IOException {
        String directory = System.getenv("GOVERNANCE_FORM_CONTRACT_OUTPUT");
        if (directory == null) return;
        new File(directory).mkdirs();
        new ObjectMapper().writeValue(new File(directory, name + ".json"), form);
    }
}
