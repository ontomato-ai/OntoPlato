package io.ontomato.dataengine.identity.spi;

/** Metadata read before the engine loads any plugin bytecode. */
public final class IdentityPluginApi {
    public static final int VERSION = 1;
    public static final String MANIFEST_HEADER = "OntoPlato-Identity-Api-Version";
    public static final String SERVICE_RESOURCE = "META-INF/services/" + IdentityPlugin.class.getName();

    private IdentityPluginApi() {}
}
