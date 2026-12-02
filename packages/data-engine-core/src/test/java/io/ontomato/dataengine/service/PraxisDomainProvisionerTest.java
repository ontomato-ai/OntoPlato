package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.assertEquals;

import org.junit.jupiter.api.Test;

class PraxisDomainProvisionerTest {

    private final PraxisDomainProvisioner provisioner = new PraxisDomainProvisioner();

    @Test
    void requestCarriesEmptyBodyAndInternalTokenWithoutCredentials() {
        var request = provisioner.buildRequest(
                "http://praxis:18600/",
                "admin-token",
                "domain/a");

        assertEquals("PUT", request.method());
        assertEquals(
                "http://praxis:18600/internal/domains/domain%2Fa",
                request.uri().toString());
        assertEquals(
                "admin-token",
                request.headers().firstValue("x-ontopraxis-admin-token").orElseThrow());
        assertEquals(0, provisioner.buildBody().size());
    }

    @Test
    void deleteRequestCarriesEncodedDomainAndInternalToken() {
        var request = provisioner.buildDeleteRequest(
                "http://praxis:18600/",
                "admin-token",
                "domain/a");

        assertEquals("DELETE", request.method());
        assertEquals(
                "http://praxis:18600/internal/domains/domain%2Fa",
                request.uri().toString());
        assertEquals(
                "admin-token",
                request.headers().firstValue("x-ontopraxis-admin-token").orElseThrow());
    }
}
