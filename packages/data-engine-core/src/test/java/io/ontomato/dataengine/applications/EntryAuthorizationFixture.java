package io.ontomato.dataengine.applications;

import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.argThat;
import static org.mockito.Mockito.doReturn;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import com.alibaba.fastjson2.JSONObject;
import io.ontomato.dataengine.core.bean.User;
import io.ontomato.dataengine.productstorage.PanelLookup;
import io.ontomato.dataengine.productstorage.PanelLookup.PanelFacts;
import io.ontomato.dataengine.service.BuiltinProductIds;
import io.ontomato.dataengine.service.authorization.AuthorizationService;
import io.ontomato.dataengine.service.authorization.AuthorizationService.*;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Kind;
import io.ontomato.dataengine.service.authorization.AuthorizationTypes.Verb;
import java.util.HashMap;
import java.util.Map;
import java.util.Objects;
import java.util.Set;
import java.util.function.BiPredicate;

final class EntryAuthorizationFixture {
    private EntryAuthorizationFixture() {}

    static AuthorizationService allowEntries() {
        return entries((actor, entry) -> true);
    }

    static AuthorizationService entries(BiPredicate<VerifiedIdentity, String> allowed) {
        var authorization = mock(AuthorizationService.class);
        when(authorization.resolveSubject(any())).thenAnswer(call ->
            new SubjectContext(call.getArgument(0), null, Map.of(), Set.of(), Set.of()));
        when(authorization.decideRegisteredApplicationEntry(any(), any(Entry.class))).thenAnswer(call -> {
            SubjectContext subject = call.getArgument(0);
            Entry entry = call.getArgument(1);
            boolean admitted = subject.identity().limit().permits(entry)
                && subject.identity().domainId().equals(entry.target().domainId())
                && allowed.test(subject.identity(), entry.target().id());
            return new Decision(admitted, admitted ? null : "ENTRY_FORBIDDEN", admitted ? null : "Entry denied");
        });
        when(authorization.decide(any(), org.mockito.ArgumentMatchers.eq(
            io.ontomato.dataengine.service.authorization.ObjectSave.request(Kind.APPLICATION))))
            .thenReturn(new Decision(true, null, null));
        when(authorization.decide(any(), any(ObjectAccess.class))).thenReturn(new Decision(false, "OBJECT_FORBIDDEN", "Edit denied"));
        when(authorization.readObjectRanges(any(), org.mockito.ArgumentMatchers.eq(Kind.PANEL), any()))
            .thenReturn(Map.of(Verb.USE, new ObjectVisibilityRange("fixture-panel-owner", Set.of(), false)));
        return authorization;
    }

    static PanelLookup allPanelsPresent() {
        return (domainId, panelIds) -> {
            var result = new HashMap<String, PanelFacts>(panelIds.size());
            for (var id : panelIds) {
                if (id != null && !id.isBlank()) {
                    result.put(id, new PanelFacts(id, BuiltinProductIds.isReserved(id) ? null : domainId, "fixture-panel-owner"));
                }
            }
            return result;
        };
    }

    static void allowEdit(AuthorizationService authorization, User user, JSONObject app) {
        doReturn(new Decision(true, null, null)).when(authorization).decide(
            argThat(ctx -> Objects.equals(user.getId(), ctx.identity().userId())),
            argThat(request -> request instanceof ObjectAccess access && access.verb() == Verb.EDIT
                && (app == null || ApplicationCatalog.applicationTarget(app).equals(access.target()))));
    }
}
