package io.ontomato.dataengine.plugins;

import java.io.IOException;
import java.io.InputStream;
import java.util.ArrayDeque;
import java.util.Arrays;
import java.util.Deque;
import java.util.HashSet;
import java.util.Map;
import java.util.Optional;
import java.util.Set;
import org.springframework.asm.ClassReader;
import org.springframework.asm.ClassVisitor;
import org.springframework.asm.MethodVisitor;
import org.springframework.asm.Opcodes;

/**
 * Pure bytecode structural verification for external Java SPI provider classes.
 *
 * <p>Uses Spring's shaded ASM {@link ClassReader} over raw {@code .class} bytes without ever
 * creating a plugin {@link ClassLoader}, loading classes, running static initializers, or
 * instantiating plugin code during read-only preflight or adoption.</p>
 */
final class PluginBytecodeInspector {
    private static final int NON_CONCRETE_MASK = Opcodes.ACC_INTERFACE
            | Opcodes.ACC_ABSTRACT
            | Opcodes.ACC_ENUM
            | Opcodes.ACC_ANNOTATION
            | Opcodes.ACC_MODULE;

    private PluginBytecodeInspector() {}

    record ProviderCheck(String problem, String staticStringType) {
        boolean valid() {
            return problem == null;
        }
    }

    private record ClassHeader(String internalName, int access, String superName, String[] interfaces) {}

    /**
     * Verifies that {@code className} exists in {@code pluginClassBytes}, is valid bytecode for a
     * concrete {@code public} class implementing {@code spiInterface} (directly or transitively),
     * and declares a {@code public} no-argument constructor.
     *
     * <p>When {@code extractConstantTypeMethod} is true, also inspects {@code type()Ljava/lang/String;}
     * purely at the bytecode level to extract a trivial constant-string return if present.</p>
     */
    static ProviderCheck verifyProvider(
            String className,
            Class<?> spiInterface,
            Map<String, byte[]> pluginClassBytes,
            ClassLoader engineClassLoader,
            boolean extractConstantTypeMethod) {
        String expectedInternal = className.replace('.', '/');
        String entryName = expectedInternal + ".class";
        byte[] bytes = pluginClassBytes.get(entryName);
        if (bytes == null) {
            return new ProviderCheck("Declared provider class not found in plugin JARs: " + className, null);
        }

        final String[] actualName = new String[1];
        final int[] classAccess = new int[1];
        final String[] superName = new String[1];
        final String[][] interfaces = new String[1][];
        final boolean[] hasPublicNoArgCtor = new boolean[1];
        final String[] constantType = new String[1];

        try {
            ClassReader reader = new ClassReader(bytes);
            reader.accept(new ClassVisitor(Opcodes.ASM9) {
                @Override
                public void visit(int version, int access, String name, String signature, String superCls, String[] ifaces) {
                    actualName[0] = name;
                    classAccess[0] = access;
                    superName[0] = superCls;
                    interfaces[0] = ifaces == null ? new String[0] : ifaces;
                }

                @Override
                public MethodVisitor visitMethod(int access, String name, String descriptor, String signature, String[] exceptions) {
                    if ("<init>".equals(name) && "()V".equals(descriptor) && (access & Opcodes.ACC_PUBLIC) != 0) {
                        hasPublicNoArgCtor[0] = true;
                        return null;
                    }
                    if (extractConstantTypeMethod
                            && "type".equals(name)
                            && "()Ljava/lang/String;".equals(descriptor)
                            && (access & Opcodes.ACC_PUBLIC) != 0
                            && (access & Opcodes.ACC_STATIC) == 0
                            && (access & Opcodes.ACC_ABSTRACT) == 0) {
                        return new ConstantStringReturnVisitor(value -> constantType[0] = value);
                    }
                    return null;
                }
            }, ClassReader.SKIP_DEBUG | ClassReader.SKIP_FRAMES);
        } catch (RuntimeException e) {
            return new ProviderCheck("Invalid bytecode for declared provider class " + className + ": " + e.getMessage(), null);
        }

        if (!expectedInternal.equals(actualName[0])) {
            return new ProviderCheck(
                    "Class bytecode name '" + actualName[0] + "' does not match declared SPI provider " + className,
                    null);
        }
        if ((classAccess[0] & Opcodes.ACC_PUBLIC) == 0) {
            return new ProviderCheck("Provider class " + className + " must be declared public", null);
        }
        if ((classAccess[0] & NON_CONCRETE_MASK) != 0) {
            return new ProviderCheck("Provider class " + className + " must be a concrete class", null);
        }
        if (!hasPublicNoArgCtor[0]) {
            return new ProviderCheck("Provider class " + className + " must declare a public no-argument constructor", null);
        }
        String spiInternal = spiInterface.getName().replace('.', '/');
        if (!implementsSpi(expectedInternal, superName[0], interfaces[0], spiInternal, pluginClassBytes, engineClassLoader)) {
            return new ProviderCheck("Provider class " + className + " does not implement " + spiInterface.getName(), null);
        }
        return new ProviderCheck(null, constantType[0]);
    }

    private static boolean implementsSpi(
            String startInternal,
            String startSuper,
            String[] startInterfaces,
            String targetSpiInternal,
            Map<String, byte[]> pluginClassBytes,
            ClassLoader engineClassLoader) {
        Deque<String> queue = new ArrayDeque<>();
        Set<String> visited = new HashSet<>();
        visited.add(startInternal);
        enqueue(queue, visited, startSuper);
        if (startInterfaces != null) {
            for (String iface : startInterfaces) {
                enqueue(queue, visited, iface);
            }
        }
        while (!queue.isEmpty()) {
            String current = queue.poll();
            if (targetSpiInternal.equals(current)) {
                return true;
            }
            if ("java/lang/Object".equals(current)) {
                continue;
            }
            Optional<ClassHeader> header = readClassHeader(current, pluginClassBytes, engineClassLoader);
            if (header.isEmpty()) {
                continue;
            }
            enqueue(queue, visited, header.get().superName());
            for (String iface : header.get().interfaces()) {
                enqueue(queue, visited, iface);
            }
        }
        return false;
    }

    private static void enqueue(Deque<String> queue, Set<String> visited, String internalName) {
        if (internalName != null && !internalName.isEmpty() && visited.add(internalName)) {
            queue.add(internalName);
        }
    }

    private static Optional<ClassHeader> readClassHeader(
            String internalName,
            Map<String, byte[]> pluginClassBytes,
            ClassLoader engineClassLoader) {
        byte[] bytes = pluginClassBytes.get(internalName + ".class");
        if (bytes == null && engineClassLoader != null) {
            try (InputStream in = engineClassLoader.getResourceAsStream(internalName + ".class")) {
                if (in != null) {
                    bytes = in.readAllBytes();
                }
            } catch (IOException ignored) {
                return Optional.empty();
            }
        }
        if (bytes == null) {
            return Optional.empty();
        }
        try {
            ClassReader reader = new ClassReader(bytes);
            String[] superHolder = new String[1];
            String[][] ifaceHolder = new String[1][];
            int[] accessHolder = new int[1];
            String[] nameHolder = new String[1];
            reader.accept(new ClassVisitor(Opcodes.ASM9) {
                @Override
                public void visit(int version, int access, String name, String signature, String superCls, String[] ifaces) {
                    nameHolder[0] = name;
                    accessHolder[0] = access;
                    superHolder[0] = superCls;
                    ifaceHolder[0] = ifaces == null ? new String[0] : Arrays.copyOf(ifaces, ifaces.length);
                }
            }, ClassReader.SKIP_CODE | ClassReader.SKIP_DEBUG | ClassReader.SKIP_FRAMES);
            return Optional.of(new ClassHeader(nameHolder[0], accessHolder[0], superHolder[0], ifaceHolder[0]));
        } catch (RuntimeException ignored) {
            return Optional.empty();
        }
    }

    /**
     * Recognizes the trivial bytecode sequence {@code LDC <String>; ARETURN} with no other instructions.
     */
    private static final class ConstantStringReturnVisitor extends MethodVisitor {
        private final java.util.function.Consumer<String> sink;
        private int step;
        private String literal;
        private boolean invalid;

        private ConstantStringReturnVisitor(java.util.function.Consumer<String> sink) {
            super(Opcodes.ASM9);
            this.sink = sink;
        }

        @Override
        public void visitLdcInsn(Object value) {
            if (!invalid && step == 0 && value instanceof String s && !s.isBlank()) {
                literal = s.trim();
                step = 1;
            } else {
                invalid = true;
            }
        }

        @Override
        public void visitInsn(int opcode) {
            if (!invalid && step == 1 && opcode == Opcodes.ARETURN) {
                step = 2;
            } else {
                invalid = true;
            }
        }

        @Override public void visitIntInsn(int opcode, int operand) { invalid = true; }
        @Override public void visitVarInsn(int opcode, int varIndex) { invalid = true; }
        @Override public void visitTypeInsn(int opcode, String type) { invalid = true; }
        @Override public void visitFieldInsn(int opcode, String owner, String name, String descriptor) { invalid = true; }
        @Override public void visitMethodInsn(int opcode, String owner, String name, String descriptor, boolean isInterface) { invalid = true; }
        @Override public void visitInvokeDynamicInsn(String name, String descriptor, org.springframework.asm.Handle bootstrapMethodHandle, Object... bootstrapMethodArguments) { invalid = true; }
        @Override public void visitJumpInsn(int opcode, org.springframework.asm.Label label) { invalid = true; }
        @Override public void visitIincInsn(int varIndex, int increment) { invalid = true; }
        @Override public void visitTableSwitchInsn(int min, int max, org.springframework.asm.Label dflt, org.springframework.asm.Label... labels) { invalid = true; }
        @Override public void visitLookupSwitchInsn(org.springframework.asm.Label dflt, int[] keys, org.springframework.asm.Label[] labels) { invalid = true; }
        @Override public void visitMultiANewArrayInsn(String descriptor, int numDimensions) { invalid = true; }

        @Override
        public void visitEnd() {
            if (!invalid && step == 2 && literal != null) {
                sink.accept(literal);
            }
        }
    }
}
