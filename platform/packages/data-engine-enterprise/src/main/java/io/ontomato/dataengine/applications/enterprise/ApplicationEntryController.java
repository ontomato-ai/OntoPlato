package io.ontomato.dataengine.applications.enterprise;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;
import io.ontomato.dataengine.applications.ApplicationAccess;
import jakarta.servlet.http.*;
import org.springframework.http.ResponseCookie;
import org.springframework.web.bind.annotation.*;

@RestController
@Owned
public class ApplicationEntryController {
    private final ApplicationAccess access;
    public ApplicationEntryController(ApplicationAccess access) {
        this.access = access;
    }
    @PutMapping("/platform/applications/entry-cookie")
    public void cookie(HttpServletRequest request, HttpServletResponse response) {
        String value = request.getHeader("tk");
        if (value == null) value=request.getHeader("X-API-Key");
        if (access.entryUser(value) == null) { response.setStatus(401); return; }
        response.addHeader("Set-Cookie",cookie(request,value).build().toString());
    }
    @DeleteMapping("/platform/applications/entry-cookie")
    public void clear(HttpServletRequest request, HttpServletResponse response) {
        response.addHeader("Set-Cookie",cookie(request,"").maxAge(0).build().toString());
    }
    private ResponseCookie.ResponseCookieBuilder cookie(HttpServletRequest request,String value) {
        String prefix=request.getHeader("X-Forwarded-Prefix");
        return ResponseCookie.from("ontomato_app_entry",value).httpOnly(true).sameSite("Lax")
            .secure("https".equals(request.getHeader("X-Forwarded-Proto")) || request.isSecure())
            .path((prefix == null ? "" : prefix) + "/");
    }
}
