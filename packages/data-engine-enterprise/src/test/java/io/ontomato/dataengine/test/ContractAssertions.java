package io.ontomato.dataengine.test;

import java.util.Objects;

/** Assertions for the dependency-free main-method contract gate. */
public final class ContractAssertions {
    private ContractAssertions() {}
    public static void assertEquals(Object expected, Object actual) {
        if (!Objects.equals(expected, actual)) throw new AssertionError("Expected " + expected + "; got " + actual);
    }
    public static void assertTrue(boolean value) { if (!value) throw new AssertionError("Expected true"); }
    public static void assertFalse(boolean value) { assertTrue(!value); }
    public static void assertNull(Object value) { assertEquals(null, value); }
    public static void assertNotNull(Object value) { assertTrue(value != null); }
    public interface Action { void run() throws Exception; }
    public static <T extends Throwable> T assertThrows(Class<T> type, Action action) {
        try { action.run(); }
        catch (Throwable error) {
            if (type.isInstance(error)) return type.cast(error);
            throw new AssertionError("Expected " + type.getName(), error);
        }
        throw new AssertionError("Expected " + type.getName());
    }
}
