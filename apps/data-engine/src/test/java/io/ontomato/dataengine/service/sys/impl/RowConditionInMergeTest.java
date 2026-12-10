package io.ontomato.dataengine.service.sys.impl;

import static io.ontomato.dataengine.service.sys.impl.ParameterizedRowConditionExecutionTest.condition;
import static io.ontomato.dataengine.service.sys.impl.ParameterizedRowConditionExecutionTest.ids;
import static io.ontomato.dataengine.service.sys.impl.ParameterizedRowConditionExecutionTest.user;
import static org.junit.jupiter.api.Assertions.*;

import java.util.List;
import java.util.Set;

import org.junit.jupiter.api.Test;


import io.ontomato.dataengine.service.sys.bean.permission.UserDataPermission;

/**
 * Several people binding one rule: a single = or in comparison with one reference becomes one in condition with
 * everyone's values, and keeps exactly the rows of binding the rule person by person, executed by a real engine.
 *
 * <p>People: boss 甲 (regions 华东, 华北), deputy 乙 (华北), emp1 丙 (no region), emp2 with an empty name and
 * region 华南.
 */
class RowConditionInMergeTest {

    static final List<String> PEOPLE = List.of("boss", "deputy", "emp1", "emp2");

    final OrganizationWorld w = world();

    static OrganizationWorld world() {
        try {
            OrganizationWorld w = OrganizationWorld.staffed();
            user(w, "boss").setUserName("甲");
            user(w, "deputy").setUserName("乙");
            user(w, "emp1").setUserName("丙");
            user(w, "emp2").setUserName("  ");
            w.customAttr("boss", "A", "region", "华东", "华北");
            w.customAttr("deputy", "A", "region", "华北");
            w.customAttr("emp1", "A", "region");
            w.customAttr("emp2", "A", "region", "华南");
            return w;
        } catch (Exception error) {
            throw new IllegalStateException(error);
        }
    }

    UserDataPermission together(String rule) {
        UserDataPermission permission = new UserDataPermission();
        permission.addRowPermission("p", "lead", w.rowRules.resolve("p", "lead", rule, PEOPLE, "A", new DerivedAttributeReads()));
        return permission;
    }

    /** The reference: each person's own binding as a separate row condition, which the engine unites. */
    UserDataPermission oneByOne(String rule) {
        UserDataPermission permission = new UserDataPermission();
        for (String person : PEOPLE) {
            permission.addRowPermission("p", "lead", w.rowRules.resolve("p", "lead", rule, List.of(person), "A", new DerivedAttributeReads()));
        }
        return permission;
    }

    @Test
    void anEqualsReferenceBecomesOneInWithTheSameRows() throws Exception {
        String rule = condition("{'operator':'logic','and':[{'field':'owner','operator':'=','value':'{{account.userName}}'}]}");
        assertEquals(Set.of("L1", "L2", "L3", "L4", "L5"), ids(together(rule)));
        assertEquals(ids(oneByOne(rule)), ids(together(rule)));
    }

    @Test
    void multiValuedAttributesAndFixedValuesMergeOnceEach() throws Exception {
        String attribute = condition("{'operator':'logic','or':[{'field':'region','operator':'in','value':'{{principal.region}}'}]}");
        assertEquals(ids(oneByOne(attribute)), ids(together(attribute)));

        String list = condition("{'operator':'logic','and':[{'field':'region','operator':'in','value':['华南','{{account.notes}}']}]}");
        user(w, "boss").setNotes("华东");
        assertEquals(ids(oneByOne(list)), ids(together(list)));
    }

    @Test
    void everyoneMissingStillGrantsNothing() throws Exception {
        String rule = condition("{'operator':'logic','and':[{'field':'owner','operator':'=','value':'{{account.notes}}'}]}");
        assertEquals(Set.of(), ids(together(rule)));
    }

    @Test
    void otherRulesStayBoundPersonByPerson() throws Exception {
        // Two references, a NOT, and a comparison besides a fixed one keep one whole condition per person.
        for (String rule : List.of(
                "{'operator':'logic','and':[{'field':'owner','operator':'=','value':'{{account.userName}}'},"
                        + "{'field':'region','operator':'in','value':'{{principal.region}}'}]}",
                "{'operator':'logic','not':[{'field':'owner','operator':'=','value':'{{account.userName}}'}]}",
                "{'operator':'logic','or':[{'field':'owner','operator':'=','value':'{{account.userName}}'},"
                        + "{'field':'region','operator':'=','value':'华南'}]}")) {
            String json = condition(rule);
            assertEquals(ids(oneByOne(json)), ids(together(json)), rule);
        }
    }

    @Test
    void oneContributorSeesOnlyTheirRows() throws Exception {
        String rule = condition("{'operator':'logic','and':[{'field':'owner','operator':'=','value':'{{account.userName}}'}]}");
        UserDataPermission permission = new UserDataPermission();
        permission.addRowPermission("p", "lead", w.rowRules.resolve("p", "lead", rule, List.of("boss"), "A", new DerivedAttributeReads()));
        assertEquals(Set.of("L1", "L4"), ids(permission));
    }
}
