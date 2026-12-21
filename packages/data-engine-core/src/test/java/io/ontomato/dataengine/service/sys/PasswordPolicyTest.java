package io.ontomato.dataengine.service.sys;

import org.junit.jupiter.api.Test;

import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertTrue;

class PasswordPolicyTest {
    @Test
    void acceptsThreeCategoriesAndRejectsCommonOrAccountDerivedPasswords() {
        assertTrue(PasswordPolicy.isValid("Canvas284", "sample-account"));
        assertTrue(PasswordPolicy.isValid("Horses!Trails", "sample-account"));
        assertFalse(PasswordPolicy.isValid("CanvasCanvas", "sample-account"));
        assertFalse(PasswordPolicy.isValid("Password123!", "sample-account"));
        assertFalse(PasswordPolicy.isValid("Sample-Account5", "sample-account"));
    }
}
