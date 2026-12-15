import pytest

from app.sync_diagnostics import diagnostic_text, format_sync_exception, SourceReadDiagnostics


def test_diagnostic_redacts_credentials_and_omits_payload_lines():
    report = diagnostic_text(
        'postgres://admin:db-pass@host/db?password=query-pass&x=1\n'
        'Authorization: Bearer bearer-value\n'
        '{"client_secret": "secret with spaces", "password": "other-pass"}\n'
        'token=raw-token api_key=api-value\n'
        'SQL: SELECT * FROM private_table\nparameters: private-value\n'
        'driver_rows: private-row\nknown-exact-secret',
        secrets=['known-exact-secret'],
    )
    for secret in ('admin', 'db-pass', 'query-pass', 'bearer-value', 'secret with spaces',
                   'other-pass', 'raw-token', 'api-value', 'private_table', 'private-value',
                   'private-row', 'known-exact-secret'):
        assert secret not in report
    assert '[REDACTED]' in report and '数据载荷已省略' in report


@pytest.mark.parametrize('limit', [0, 5, 100, 24000])
def test_report_is_bounded_with_visible_head_and_tail(limit):
    report = diagnostic_text('HEAD-' + 'x' * 30000 + '-TAIL', limit=limit)
    assert len(report) <= limit
    if limit >= 100:
        assert report.startswith('HEAD-') and report.endswith('-TAIL')
        assert '已截取首尾' in report


def test_exception_chain_includes_locations_without_local_variables_or_source():
    try:
        hidden_local = 'do-not-show-source-or-locals'
        try:
            raise ValueError('password=private-target-pass')
        except ValueError as cause:
            raise RuntimeError('plain-target-secret') from cause
    except RuntimeError as exc:
        report = format_sync_exception(exc, context={'批次 ID': 42}, target={
            'auth_config': {'password': 'plain-target-secret'},
        })
    assert 'RuntimeError' in report and '原因 ValueError' in report
    assert 'test_sync_diagnostics.py:' in report and '批次 ID：42' in report
    assert hidden_local not in report
    assert 'private-target-pass' not in report and 'plain-target-secret' not in report


def test_attempt_history_keeps_first_and_latest_when_configuration_is_large():
    report = SourceReadDiagnostics(operation='读取', endpoint='http://backend/api',
                                   project_id=1, datasource_id=2, table='t')
    for number in range(1, 31):
        report.record(RuntimeError('failed'), attempt=number, elapsed=number, phase='读取')
    result = str(report.failure(RuntimeError('last'), label='失败', elapsed=31))
    assert '第 1 次' in result and '第 30 次' in result
    assert '共尝试 30 次' in result and len(report.attempts) == 12


def test_multiline_orm_sql_and_parameters_are_omitted():
    text = diagnostic_text('driver failed\n[SQL: SELECT secret_column\nFROM private_table]\n'
                           '[parameters: {"value": "private-business-value"}]\nnext diagnostic')
    assert 'secret_column' not in text and 'private_table' not in text
    assert 'private-business-value' not in text
    assert 'driver failed' in text and 'next diagnostic' in text
