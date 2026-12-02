package io.ontomato.dataengine.dao.sys;

import java.util.Collection;


import io.ontomato.dataengine.core.bean.Condition;

import lombok.AllArgsConstructor;
import lombok.Builder;
import lombok.Data;
import lombok.NoArgsConstructor;

@Data
@Builder
@NoArgsConstructor
@AllArgsConstructor
public class CSysSaTokenKV implements Condition {

    private String id;

    private Collection<String> ids;

    private String idEqual;

    private String val;

    private Collection<String> vals;

    private String valEqual;

    private Long timeout;

    private Collection<Long> timeouts;

    private Long startTimeout;

    private Long endTimeout;


}
