package io.ontomato.dataengine.controller;

import io.ontomato.dataengine.service.authorization.ManagementRequestAccess.Owned;

import java.util.List;

import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import io.ontomato.dataengine.core.bean.R;
import io.ontomato.dataengine.service.impl.DomainSvcImpl;
import io.ontomato.dataengine.service.impl.DomainSvcImpl.DomainWithAdmins;
import lombok.RequiredArgsConstructor;

@RestController
@Owned
@RequestMapping("/domain")
@RequiredArgsConstructor
public class DomainEnterpriseController {

    private final DomainSvcImpl domainSvc;
    @PostMapping("/listWithAdmins")
    public R<List<DomainWithAdmins>> listWithAdmins() {
        return R.ok(domainSvc.listWithAdmins());
    }
}
