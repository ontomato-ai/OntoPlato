import java.nio.file.Files;
import java.nio.file.Path;

import org.objectweb.asm.AnnotationVisitor;
import org.objectweb.asm.ClassWriter;
import org.objectweb.asm.MethodVisitor;
import org.objectweb.asm.Opcodes;

/**
 * Emits the fusion ping controller as bytecode.
 *
 * The engine's own classes are compiled for Java 21 while the only compiler
 * available here is 17, so the extension cannot reference them at compile time.
 * Emitting the class directly keeps the Spring annotations (scanned at startup)
 * and the platform's access-rule annotation without importing either class.
 */
public final class FusionGenerate implements Opcodes {

    public static void main(String[] args) throws Exception {
        Path out = Path.of(args[0], "io", "ontomato", "dataengine", "fusion");
        Files.createDirectories(out);

        ClassWriter writer = new ClassWriter(ClassWriter.COMPUTE_FRAMES | ClassWriter.COMPUTE_MAXS);
        writer.visit(V17, ACC_PUBLIC, "io/ontomato/dataengine/fusion/FusionPingController", null,
                "java/lang/Object", null);
        writer.visitAnnotation("Lorg/springframework/web/bind/annotation/RestController;", true).visitEnd();
        arrayAnnotation(writer, "org/springframework/web/bind/annotation/RequestMapping", "/platform/fusion");
        writer.visitEnd();

        // Spring needs a no-argument constructor to instantiate the controller.
        MethodVisitor init = writer.visitMethod(ACC_PUBLIC, "<init>", "()V", null, null);
        init.visitCode();
        init.visitVarInsn(ALOAD, 0);
        init.visitMethodInsn(INVOKESPECIAL, "java/lang/Object", "<init>", "()V", false);
        init.visitInsn(RETURN);
        init.visitMaxs(0, 0);
        init.visitEnd();

        // The engine resolves this bean by name; the field type stays Object so
        // nothing here depends on engine classes at compile time.
        org.objectweb.asm.FieldVisitor bean = writer.visitField(ACC_PRIVATE, "businessConfigService",
                "Lio/ontomato/dataengine/service/BusinessConfigService;", null, null);
        bean.visitAnnotation("Lorg/springframework/beans/factory/annotation/Autowired;", true).visitEnd();
        bean.visitEnd();

        MethodVisitor tables = writer.visitMethod(ACC_PUBLIC, "tables", "(Ljava/lang/String;Ljava/lang/Integer;Ljava/lang/String;Ljava/lang/String;)Ljava/util/Map;", null, null);
        arrayAnnotation(tables, "org/springframework/web/bind/annotation/GetMapping", "/tables");
        simpleAnnotation(tables, "io/ontomato/dataengine/service/authorization/ManagementEndpoint", "members.read");
        // Parameters must be declared before their annotations can be attached.
        tables.visitParameter("schema", 0);
        tables.visitParameter("limit", 0);
        tables.visitParameter("cursor", 0);
        tables.visitParameter("datasourceId", 0);
        optionalParam(tables, 0, "schema", "Ljava/lang/String;");
        optionalParam(tables, 1, "limit", "Ljava/lang/Integer;");
        optionalParam(tables, 2, "cursor", "Ljava/lang/String;");
        optionalParam(tables, 3, "datasourceId", "Ljava/lang/String;");
        tables.visitCode();
        tables.visitVarInsn(ALOAD, 0);
        tables.visitFieldInsn(GETFIELD, "io/ontomato/dataengine/fusion/FusionPingController",
                "businessConfigService", "Lio/ontomato/dataengine/service/BusinessConfigService;");
        tables.visitVarInsn(ALOAD, 1);
        tables.visitVarInsn(ALOAD, 2);
        tables.visitVarInsn(ALOAD, 3);
        tables.visitVarInsn(ALOAD, 4);
        tables.visitMethodInsn(INVOKESTATIC, "io/ontomato/dataengine/fusion/FusionTables", "tables",
                "(Ljava/lang/Object;Ljava/lang/String;Ljava/lang/Integer;Ljava/lang/String;Ljava/lang/String;)Ljava/util/Map;", false);
        tables.visitInsn(ARETURN);
        tables.visitMaxs(0, 0);
        tables.visitEnd();

        MethodVisitor method = writer.visitMethod(ACC_PUBLIC, "ping", "()Ljava/util/Map;", null, null);
        arrayAnnotation(method, "org/springframework/web/bind/annotation/GetMapping", "/ping");
        simpleAnnotation(method, "io/ontomato/dataengine/service/authorization/ManagementEndpoint", "members.read");
        method.visitCode();
        method.visitLdcInsn("ok");
        method.visitInsn(ICONST_1);
        method.visitMethodInsn(INVOKESTATIC, "java/lang/Boolean", "valueOf", "(Z)Ljava/lang/Boolean;", false);
        method.visitLdcInsn("component");
        method.visitLdcInsn("data-engine");
        method.visitMethodInsn(INVOKESTATIC, "java/util/Map", "of",
                "(Ljava/lang/Object;Ljava/lang/Object;Ljava/lang/Object;Ljava/lang/Object;)Ljava/util/Map;", true);
        method.visitInsn(ARETURN);
        method.visitMaxs(0, 0);
        method.visitEnd();

        Files.write(out.resolve("FusionPingController.class"), writer.toByteArray());
        System.out.println("generated " + out.resolve("FusionPingController.class"));
    }

    /** For attributes declared as String[] (Spring's value). */
    private static void arrayAnnotation(Object target, String descriptorName, String value) {
        AnnotationVisitor annotation = open(target, descriptorName);
        AnnotationVisitor array = annotation.visitArray("value");
        array.visit(null, value);
        array.visitEnd();
        annotation.visitEnd();
    }

    /** For attributes declared as String. */
    private static void simpleAnnotation(Object target, String descriptorName, String value) {
        AnnotationVisitor annotation = open(target, descriptorName);
        annotation.visit("value", value);
        annotation.visitEnd();
    }

    /** Optional query parameter: @RequestParam(value = ..., required = false). */
    private static void optionalParam(MethodVisitor method, int index, String name, String descriptor) {
        AnnotationVisitor annotation = method.visitParameterAnnotation(index,
                "Lorg/springframework/web/bind/annotation/RequestParam;", true);
        annotation.visit("value", name);
        annotation.visit("required", false);
        annotation.visitEnd();
    }

    private static AnnotationVisitor open(Object target, String descriptorName) {
        String descriptor = "L" + descriptorName + ";";
        if (target instanceof ClassWriter writer) {
            return writer.visitAnnotation(descriptor, true);
        }
        return ((MethodVisitor) target).visitAnnotation(descriptor, true);
    }

    private FusionGenerate() {
    }
}
