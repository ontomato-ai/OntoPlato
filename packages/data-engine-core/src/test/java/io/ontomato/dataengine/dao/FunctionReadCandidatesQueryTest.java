package io.ontomato.dataengine.dao;

import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

import java.util.List;
import java.sql.ResultSet;
import java.sql.SQLException;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.jdbc.core.RowMapper;

class FunctionReadCandidatesQueryTest {
  @Test
  void readCandidateQueriesSelectEveryColumnRequiredByTheMapper() {
    var jdbc = mock(JdbcTemplate.class);
    when(jdbc.query(anyString(), any(RowMapper.class), eq("domain-a"))).thenAnswer(invocation -> {
      var row = mock(ResultSet.class);
      when(row.getString("id")).thenReturn("fn-1");
      when(row.getString("operation")).thenReturn("OPERATION_READ");
      when(row.getString("domain_id")).thenReturn("domain-a");
      when(row.getString("created_by")).thenReturn("owner-1");
      when(row.getString("coauthor_ids")).thenReturn("[]");
      when(row.getBoolean("published")).thenReturn(true);
      when(row.getString("scope")).thenReturn("domain");
      @SuppressWarnings("unchecked")
      var mapper = (RowMapper<io.ontomato.dataengine.bean.function.Function>) invocation.getArgument(1);
      try {
        assertEquals("domain", mapper.mapRow(row, 0).getScope());
      } catch (SQLException error) {
        throw new AssertionError(error);
      }
      return List.of();
    });
    var dao = FunctionDao.fromJdbc(jdbc);
    var sql = ArgumentCaptor.forClass(String.class);

    dao.queryReadCandidates("domain-a");

    org.mockito.Mockito.verify(jdbc).query(sql.capture(), any(RowMapper.class), eq("domain-a"));
    assertTrue(sql.getValue().contains("published, scope"));
  }
}
