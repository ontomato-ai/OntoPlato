package io.ontomato.dataengine.test;

import java.lang.reflect.Field;
import java.lang.reflect.InvocationHandler;
import java.lang.reflect.Method;
import java.lang.reflect.Proxy;
import java.util.Collection;
import java.util.List;
import java.util.Objects;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicLong;

import io.ontomato.dataengine.core.bean.Condition;
import io.ontomato.dataengine.core.bean.Entity;
import io.ontomato.dataengine.core.bean.Page;
import io.ontomato.dataengine.core.db.jdbc.TableDesc.DatabaseSequence;

/**
 * Small behavior-oriented DAO double for main-method service tests.
 */
public final class InMemoryDao<E extends Entity> implements InvocationHandler {

    private final List<E> records = new java.util.concurrent.CopyOnWriteArrayList<>();
    private final AtomicInteger nextId = new AtomicInteger(1);
    private final AtomicLong nextSequence = new AtomicLong(1);

    public InMemoryDao(Collection<E> initial) {
        if (initial != null) {
            for (E record : initial) {
                assignDatabaseSequences(record);
                records.add(record);
            }
        }
    }

    @SuppressWarnings("unchecked")
    public <D> D proxy(Class<D> daoType) {
        return (D) Proxy.newProxyInstance(
                daoType.getClassLoader(), new Class<?>[] { daoType }, this);
    }

    public List<E> records() {
        return records;
    }

    @Override
    public Object invoke(Object proxy, Method method, Object[] args) throws Throwable {
        String name = method.getName();
        if (method.getDeclaringClass() == Object.class) {
            return method.invoke(this, args);
        }
        if ("getById".equals(name)) {
            return records.stream().filter(record -> Objects.equals(record.getId(), args[0]))
                    .findFirst().orElse(null);
        }
        if ("getByIds".equals(name)) {
            Collection<?> ids = (Collection<?>) args[0];
            if (ids == null || ids.isEmpty()) return List.of();
            return records.stream().filter(record -> record.getId() != null && ids.contains(record.getId())).toList();
        }
        if ("queryList".equals(name) || "queryPage".equals(name)) {
            Condition condition = condition(args);
            List<E> result = records.stream().filter(record -> matches(record, condition)).toList();
            if (args != null && args.length >= 3 && args[0] instanceof Integer pageNum
                    && args[1] instanceof Integer pageSize) {
                int from = Math.min((pageNum - 1) * pageSize, result.size());
                int to = Math.min(from + pageSize, result.size());
                return "queryPage".equals(name) ? new Page<>(pageNum, pageSize, result.size(), result.subList(from, to))
                        : result.subList(from, to);
            }
            return result;
        }
        if ("insert".equals(name) || "saveOrUpdate".equals(name)) {
            E record = entity(args[0]);
            save(record);
            return record.getId();
        }
        if ("insertBatch".equals(name) || "updateBatch".equals(name)) {
            Collection<?> values = (Collection<?>) args[0];
            for (Object value : values) save(entity(value));
            return values.size();
        }
        if ("update".equals(name) || "updateSelective".equals(name)) {
            E record = entity(args[1]);
            record.setId((String) args[0]);
            if ("updateSelective".equals(name)) {
                E stored = records.stream().filter(row -> row.getId().equals(args[0])).findFirst().orElseThrow();
                for (Method getter : record.getClass().getMethods()) {
                    if (!getter.getName().startsWith("get") || getter.getParameterCount() != 0
                            || getter.getName().equals("getClass")) continue;
                    Object value = getter.invoke(record);
                    if (value != null) stored.getClass().getMethod("set" + getter.getName().substring(3),
                            getter.getReturnType()).invoke(stored, value);
                }
                record = stored;
            }
            save(record);
            return record.getId();
        }
        if ("deleteById".equals(name)) {
            records.removeIf(record -> Objects.equals(record.getId(), args[0]));
            return null;
        }
        if ("deleteByIds".equals(name)) {
            Collection<?> ids = (Collection<?>) args[0];
            if (ids == null || ids.isEmpty()) return null;
            records.removeIf(record -> record.getId() != null && ids.contains(record.getId()));
            return null;
        }
        if ("deleteByCdt".equals(name)) {
            Condition condition = (Condition) args[0];
            records.removeIf(record -> matches(record, condition));
            return null;
        }
        if ("deleteAll".equals(name)) {
            records.clear();
            return null;
        }
        return primitiveDefault(method.getReturnType());
    }

    private Condition condition(Object[] args) {
        if (args == null) return null;
        for (Object arg : args) {
            if (arg instanceof Condition condition) return condition;
        }
        return null;
    }

    private boolean matches(E record, Condition condition) {
        if (condition == null) return true;
        for (Method getter : condition.getClass().getMethods()) {
            if (!getter.getName().startsWith("get") || getter.getParameterCount() != 0
                    || "getClass".equals(getter.getName())) continue;
            Object expected;
            try {
                expected = getter.invoke(condition);
            } catch (ReflectiveOperationException error) {
                throw new IllegalStateException(error);
            }
            if (expected == null) continue;
            String conditionField = decapitalize(getter.getName().substring(3));
            boolean collection = expected instanceof Collection<?>;
            String entityField = conditionField;
            if (entityField.endsWith("Equal")) {
                entityField = entityField.substring(0, entityField.length() - "Equal".length());
            } else if (collection && entityField.endsWith("s")) {
                entityField = entityField.substring(0, entityField.length() - 1);
            } else if (entityField.startsWith("start") || entityField.startsWith("end")) {
                continue;
            }
            Object actual = property(record, entityField);
            if (collection) {
                // SQL IN never matches NULL; immutable collections throw NPE on contains(null).
                if (actual == null || !((Collection<?>) expected).contains(actual)) return false;
            } else if (expected instanceof String text && conditionField.equals(entityField)) {
                // Condition2Sql turns a String condition named after the entity field into LIKE %value%.
                if (!(actual instanceof String value && value.contains(text))) return false;
            } else if (!Objects.equals(expected, actual)) {
                return false;
            }
        }
        return true;
    }

    private Object property(E record, String field) {
        String getterName = "get" + Character.toUpperCase(field.charAt(0)) + field.substring(1);
        try {
            return record.getClass().getMethod(getterName).invoke(record);
        } catch (ReflectiveOperationException error) {
            throw new IllegalStateException("No property " + field + " on " + record.getClass().getSimpleName(), error);
        }
    }

    @SuppressWarnings("unchecked")
    private E entity(Object value) {
        return (E) value;
    }

    private void save(E record) {
        if (record.getId() == null) record.setId("test-" + nextId.getAndIncrement());
        assignDatabaseSequences(record);
        records.removeIf(existing -> Objects.equals(existing.getId(), record.getId()));
        records.add(record);
    }

    private void assignDatabaseSequences(E record) {
        if (record == null) return;
        for (Class<?> type = record.getClass(); type != null && type != Object.class; type = type.getSuperclass()) {
            for (Field field : type.getDeclaredFields()) {
                if (!field.isAnnotationPresent(DatabaseSequence.class) || field.getType() != Long.class) continue;
                try {
                    field.setAccessible(true);
                    if (field.get(record) == null) {
                        field.set(record, nextSequence.getAndIncrement());
                    }
                } catch (IllegalAccessException error) {
                    throw new IllegalStateException("Cannot populate @DatabaseSequence field " + field.getName(), error);
                }
            }
        }
    }

    private String decapitalize(String value) {
        return Character.toLowerCase(value.charAt(0)) + value.substring(1);
    }

    private Object primitiveDefault(Class<?> type) {
        if (!type.isPrimitive()) return null;
        if (type == boolean.class) return false;
        if (type == char.class) return '\0';
        return 0;
    }
}
