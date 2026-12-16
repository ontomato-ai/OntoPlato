package io.ontomato.dataengine.service;

import static org.junit.jupiter.api.Assertions.*;

import io.ontomato.dataengine.service.ComponentReferences.Source;
import io.ontomato.dataengine.service.authorization.AuthorizationPolicies;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import org.junit.jupiter.api.Test;

class ComponentReferencesTest {
    @Test
    void classifiesAllFourSourcesWithoutPrefixGuessing() {
        var sdk = ComponentReferences.parse("@ontomato/sdk:ObjectList");
        assertNotNull(sdk);
        assertEquals(Source.SDK, sdk.source());
        assertEquals("@ontomato/sdk", sdk.packageName());
        assertEquals("ObjectList", sdk.memberName());
        assertEquals("@ontomato/sdk:ObjectList", sdk.declarationId());

        var platform = ComponentReferences.parse("charts:Pie");
        assertNotNull(platform);
        assertEquals(Source.PLATFORM_PACKAGE, platform.source());
        assertEquals("charts", platform.packageRef());
        assertEquals("charts", platform.packageName());
        assertEquals("Pie", platform.memberName());
        assertEquals("charts:Pie", platform.declarationId());

        var scopedPlatform = ComponentReferences.parse("@acme/charts:Pie");
        assertNotNull(scopedPlatform);
        assertEquals(Source.PLATFORM_PACKAGE, scopedPlatform.source());
        assertEquals("@acme/charts", scopedPlatform.packageName());

        // Two-part "domain-package:Pie" remains a platform package named "domain-package".
        var literalPlatform = ComponentReferences.parse("domain-package:Pie");
        assertNotNull(literalPlatform);
        assertEquals(Source.PLATFORM_PACKAGE, literalPlatform.source());
        assertEquals("domain-package", literalPlatform.packageRef());
        assertEquals("domain-package", literalPlatform.packageName());
        assertEquals("Pie", literalPlatform.memberName());
        assertEquals("domain-package:Pie", literalPlatform.declarationId());

        var domainPkg = ComponentReferences.parse("domain-package:charts:Pie");
        assertNotNull(domainPkg);
        assertEquals(Source.DOMAIN_PACKAGE, domainPkg.source());
        assertEquals("domain-package:charts", domainPkg.packageRef());
        assertEquals("charts", domainPkg.packageName());
        assertEquals("Pie", domainPkg.memberName());
        assertEquals("charts:Pie", domainPkg.declarationId());

        var scopedDomainPkg = ComponentReferences.parse("domain-package:@acme/charts:Pie");
        assertNotNull(scopedDomainPkg);
        assertEquals(Source.DOMAIN_PACKAGE, scopedDomainPkg.source());
        assertEquals("domain-package:@acme/charts", scopedDomainPkg.packageRef());
        assertEquals("@acme/charts", scopedDomainPkg.packageName());
        assertEquals("Pie", scopedDomainPkg.memberName());
        assertEquals("@acme/charts:Pie", scopedDomainPkg.declarationId());

        var standalone = ComponentReferences.parse("domain-component:11111111-1111-4111-8111-111111111111");
        assertNotNull(standalone);
        assertEquals(Source.DOMAIN_COMPONENT, standalone.source());
        assertEquals("11111111-1111-4111-8111-111111111111", standalone.memberName());
    }

    @Test
    void rejectsMalformedOrReservedComponentIds() {
        assertNull(ComponentReferences.parse(null));
        assertNull(ComponentReferences.parse(""));
        assertNull(ComponentReferences.parse("Pie"));
        assertNull(ComponentReferences.parse("domain-package:"));
        assertNull(ComponentReferences.parse("domain-package:charts:"));
        assertNull(ComponentReferences.parse("domain-package:charts:Pie:extra"));
        assertNull(ComponentReferences.parse("domain-package:domain-component:Pie"));
        assertNull(ComponentReferences.parse("domain-package:UPPER:Pie"));
        assertNull(ComponentReferences.parse("domain-component:"));
        assertNull(ComponentReferences.parse("domain-package:charts:" + "a".repeat(200)));

        assertFalse(ComponentReferences.isValidPackageName("domain-component"));
        assertTrue(ComponentReferences.isValidPackageName("domain-package"));
        assertTrue(ComponentReferences.isValidPackageName("@acme/charts"));
        assertFalse(ComponentReferences.isValidPackageName("BadName"));
    }

    @Test
    void builtinProductClassificationNeverTreatsDomainPackageMembersAsBuiltin() {
        assertTrue(AuthorizationPolicies.builtinProduct(Kind.COMPONENT, "@ontomato/sdk:ObjectList"));
        assertTrue(AuthorizationPolicies.builtinProduct(Kind.COMPONENT, "charts:Pie"));
        assertTrue(AuthorizationPolicies.builtinProduct(Kind.COMPONENT, "domain-package:Pie"));
        assertFalse(AuthorizationPolicies.builtinProduct(Kind.COMPONENT, "domain-component:1"));
        assertFalse(AuthorizationPolicies.builtinProduct(Kind.COMPONENT, "domain-package:charts:Pie"));
        assertFalse(AuthorizationPolicies.builtinProduct(Kind.COMPONENT, "domain-package:@acme/charts:Pie"));
        assertFalse(AuthorizationPolicies.builtinProduct(Kind.COMPONENT, "domain-package:charts:Pie:extra"));
    }
}
