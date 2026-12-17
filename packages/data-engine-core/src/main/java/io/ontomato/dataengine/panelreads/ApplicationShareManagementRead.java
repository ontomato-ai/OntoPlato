package io.ontomato.dataengine.panelreads;

import io.ontomato.dataengine.applications.ApplicationShareLinks;
import io.ontomato.dataengine.service.QueryAccessService.Access;
import io.ontomato.dataengine.service.authorization.AuthorizationService.SubjectContext;
import java.util.Map;
import java.util.concurrent.Callable;
import java.util.function.Supplier;
import lombok.RequiredArgsConstructor;
import org.springframework.context.i18n.LocaleContextHolder;
import org.springframework.stereotype.Component;
import org.springframework.web.context.request.RequestContextHolder;
import org.springframework.web.context.request.ServletRequestAttributes;

@Component
@RequiredArgsConstructor
final class ApplicationShareManagementRead implements PreparedMetadataRead {
    private final ApplicationShareLinks shares;

    @Override public String type() { return ApplicationShareLinks.TYPE; }
    @Override public String name() { return "list"; }
    @Override public boolean acceptsCallerScope() { return false; }

    @Override
    public Supplier<Object> prepare(SubjectContext subject, Map<String, Object> parameters,
            long deadlineNanos, Callable<Access> captureQueryAccess) {
        var attributes = (ServletRequestAttributes) RequestContextHolder.currentRequestAttributes();
        var read = shares.prepareManagementList(attributes.getRequest(), parameters, LocaleContextHolder.getLocale());
        return read::get;
    }
}
