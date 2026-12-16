package io.ontomato.dataengine.service.sys.impl;

import static org.junit.jupiter.api.Assertions.assertEquals;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;

import org.junit.jupiter.api.Test;

import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.dao.sys.SysDataPermission;
import io.ontomato.dataengine.dao.sys.SysDataPermissionDao;
import io.ontomato.dataengine.dao.sys.SysPost;
import io.ontomato.dataengine.dao.sys.SysPostDao;
import io.ontomato.dataengine.dao.sys.SysRolePostRlt;
import io.ontomato.dataengine.dao.sys.SysRolePostRltDao;
import io.ontomato.dataengine.dao.sys.SysRoleUserRlt;
import io.ontomato.dataengine.dao.sys.SysRoleUserRltDao;
import io.ontomato.dataengine.service.SchemaImportAuthorization;
import io.ontomato.dataengine.test.InMemoryDao;

class SchemaImportAuthorizationTest {

    @Test
    void grantUsesThePostsSelectedBeforeTheImport() throws Exception {
        InMemoryDao<SysRoleUserRlt> users = new InMemoryDao<>(List.of(
                SysRoleUserRlt.builder().id("ru").userId("u").roleId("r").build()));
        InMemoryDao<SysRolePostRlt> posts = new InMemoryDao<>(List.of(
                SysRolePostRlt.builder().id("rp1").roleId("r").postId("post-1").postType(2).build(),
                SysRolePostRlt.builder().id("rp2").roleId("r").postId("post-2").postType(2).build()));
        InMemoryDao<SysDataPermission> permissions = new InMemoryDao<>(List.of());
        SchemaPermissionServiceImpl service = service(users, posts, permissions);

        SchemaImportAuthorization authorization = service.prepareImport(user("u"));
        posts.records().clear();
        posts.records().add(SysRolePostRlt.builder().id("rp-new").roleId("r").postId("post-new").postType(2).build());

        service.grantImport(authorization, List.of(classDef()));

        assertEquals(List.of("post-1"), grantedPosts(permissions));
    }

    @Test
    void concurrentPreparesKeepSeparateTargets() throws Exception {
        InMemoryDao<SysRoleUserRlt> users = new InMemoryDao<>(List.of(
                SysRoleUserRlt.builder().id("ru-a").userId("a").roleId("ra").build(),
                SysRoleUserRlt.builder().id("ru-b").userId("b").roleId("rb").build()));
        InMemoryDao<SysRolePostRlt> posts = new InMemoryDao<>(List.of(
                SysRolePostRlt.builder().id("rp-a").roleId("ra").postId("post-a").postType(2).build(),
                SysRolePostRlt.builder().id("rp-b").roleId("rb").postId("post-b").postType(2).build()));
        InMemoryDao<SysDataPermission> permissions = new InMemoryDao<>(List.of());
        SchemaPermissionServiceImpl service = service(users, posts, permissions);

        ExecutorService pool = Executors.newFixedThreadPool(2);
        try {
            Future<SchemaImportAuthorization> first = pool.submit(() -> service.prepareImport(user("a")));
            Future<SchemaImportAuthorization> second = pool.submit(() -> service.prepareImport(user("b")));
            SchemaImportAuthorization authorizationA = first.get();
            SchemaImportAuthorization authorizationB = second.get();
            posts.records().clear();
            posts.records().add(SysRolePostRlt.builder().id("rp-x").roleId("ra").postId("post-x").postType(2).build());
            posts.records().add(SysRolePostRlt.builder().id("rp-y").roleId("rb").postId("post-y").postType(2).build());

            service.grantImport(authorizationA, List.of(classDef()));
            service.grantImport(authorizationB, List.of(classDef()));

            assertEquals(List.of("post-a", "post-b"), grantedPosts(permissions));
        } finally {
            pool.shutdownNow();
        }
    }

    @Test
    void skipsFullDataPoliciesOnSchemaImport() throws Exception {
        InMemoryDao<SysRoleUserRlt> users = new InMemoryDao<>(List.of(
                SysRoleUserRlt.builder().id("ru").userId("u").roleId("r").build()));
        InMemoryDao<SysRolePostRlt> rolePosts = new InMemoryDao<>(List.of(
                SysRolePostRlt.builder().id("rp1").roleId("r").postId("post-full").postType(2).build(),
                SysRolePostRlt.builder().id("rp2").roleId("r").postId("post-regular").postType(2).build()));
        SysPost full = new SysPost();
        full.setId("post-full");
        full.setPostType(2);
        full.setFullData(1);
        SysPost regular = new SysPost();
        regular.setId("post-regular");
        regular.setPostType(2);
        regular.setFullData(0);
        InMemoryDao<SysPost> postStore = new InMemoryDao<>(List.of(full, regular));
        InMemoryDao<SysDataPermission> permissions = new InMemoryDao<>(List.of());
        SchemaPermissionServiceImpl service = service(users, rolePosts, permissions, postStore);

        SchemaImportAuthorization authorization = service.prepareImport(user("u"));
        service.grantImport(authorization, List.of(classDef()));

        // When the first selected policy is already full-data, skip per-class grants so the next regular policy is not widened.
        assertEquals(List.of(), grantedPosts(permissions));
    }

    private static SchemaPermissionServiceImpl service(
            InMemoryDao<SysRoleUserRlt> users,
            InMemoryDao<SysRolePostRlt> posts,
            InMemoryDao<SysDataPermission> permissions) throws Exception {
        return service(users, posts, permissions, new InMemoryDao<>(List.of()));
    }

    private static SchemaPermissionServiceImpl service(
            InMemoryDao<SysRoleUserRlt> users,
            InMemoryDao<SysRolePostRlt> posts,
            InMemoryDao<SysDataPermission> permissions,
            InMemoryDao<SysPost> postStore) throws Exception {
        SchemaPermissionServiceImpl service = new SchemaPermissionServiceImpl();
        set(service, "roleUserRltDao", users.proxy(SysRoleUserRltDao.class));
        set(service, "rolePostRltDao", posts.proxy(SysRolePostRltDao.class));
        set(service, "dataPermissionDao", permissions.proxy(SysDataPermissionDao.class));
        set(service, "postDao", postStore.proxy(SysPostDao.class));
        return service;
    }

    private static void set(Object target, String field, Object value) throws Exception {
        var declared = target.getClass().getDeclaredField(field);
        declared.setAccessible(true);
        declared.set(target, value);
    }

    private static User user(String id) {
        return new User() {
            @Override
            public String getId() {
                return id;
            }

            @Override
            public String getLoginCode() {
                return id;
            }

            @Override
            public String getUserName() {
                return id;
            }

            @Override
            public boolean isEnable() {
                return true;
            }

            @Override
            public String getDomainId() {
                return "d";
            }
        };
    }

    private static Map<String, Object> classDef() {
        return Map.of("className", "Order", "attrs", List.of(Map.of("name", "id", "enable", true)));
    }

    private static List<String> grantedPosts(InMemoryDao<SysDataPermission> permissions) {
        List<String> posts = new ArrayList<>();
        for (SysDataPermission permission : permissions.records()) {
            posts.add(permission.getPostId());
        }
        return posts;
    }
}
