package io.ontomato.dataengine.dao.sys;

import java.util.List;

import io.ontomato.dataengine.core.db.Dao;

public interface SysSaTokenKVDao extends Dao<SysSaTokenKV, CSysSaTokenKV> {
    List<SysSaTokenKV> findUnexpired(long now);
}
