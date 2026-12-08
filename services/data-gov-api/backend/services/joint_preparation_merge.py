"""Assemble a complete version from immutable delivered partitions without invoking a model."""
from collections import Counter
from uuid import uuid4

from sqlalchemy import func, select, text

from app.models.joint_preparation import JointPreparationGroup as Group
from services.joint_instance_extraction import _match_key
from services.joint_result_visibility import review_policy
from services.sample_evidence import digest
from services.sql_dataset_service import SqlDatasetError
from services.typed_values import decode_persisted_row


class CompletePreparation:
    delivery_kind = 'preparation_complete'

    def __init__(self, run):
        self.run = run

    async def copy_delivered_rows(self, db, rows):
        run, plan = self.run, self.run.request['plan']
        coverage = run.snapshot['coverage']
        await review_policy(db, run.project_id, {'plan':plan, 'source_coverage':coverage})
        source_fields = plan['joint_extraction'].get('group_fields') or plan['source_key_fields']
        group_fields = [next(name for name, field in plan['columns'].items() if field == key) for key in source_fields]
        partitions = (await db.execute(select(Group.delivery, func.count()).where(Group.run_id == run.id)
                                       .group_by(Group.delivery))).all()
        expected = {}
        group_count = 0
        for receipt, groups in partitions:
            if not receipt or receipt['group_count'] != groups:
                raise SqlDatasetError('该准备任务缺少完整的分组交付凭据')
            expected[receipt['table_name']] = receipt
            group_count += groups
        if group_count != run.snapshot['total_groups']:
            raise SqlDatasetError('交付范围与冻结业务组总数不符')
        verified = await db.scalar(text("""
            WITH partitions AS (SELECT DISTINCT delivery AS d FROM joint_preparation_groups WHERE run_id=:run)
            SELECT count(*) FROM partitions p
              JOIN data_sources s ON s.id=(p.d->>'datasource_id')::bigint AND s.project_id=:project
              JOIN table_schemas t ON t.data_source_id=s.id AND t.table_name=p.d->>'table_name'
              JOIN source_data_revisions v ON v.id=(p.d->>'data_revision_id')::bigint AND v.datasource_id=s.id
                   AND v.project_id=s.project_id AND v.status='accepted'
             WHERE t.semantic_metadata->'instance_derivation'->>'result_fingerprint'=p.d->>'result_fingerprint'
               AND t.semantic_metadata->'instance_derivation'->>'data_revision_id'=p.d->>'data_revision_id'
               AND t.row_count=(p.d->>'row_count')::bigint
        """), {'run':run.id,'project':run.project_id})
        if verified != len(expected):
            raise SqlDatasetError('已交付分片缺少项目内的冻结版本或数据修订')

        # Store only ordering keys in PostgreSQL. Read the typed row from the ordinary managed store.
        ordering = 'joint_delivery_order_' + uuid4().hex
        await db.execute(text(f'CREATE TEMP TABLE {ordering} (row_id bigint PRIMARY KEY, group_id text, idx bigint) ON COMMIT DROP'))
        source = await db.stream(text("""
            WITH partitions AS (
                SELECT DISTINCT (delivery->>'datasource_id')::bigint AS ds, delivery->>'table_name' AS t
                  FROM joint_preparation_groups WHERE run_id=:run
            )
            SELECT r.id, r.row_index, r.table_name, r.data_revision_id, r.row_data, r.source_row_ref
              FROM partitions p JOIN datasource_rows r ON r.datasource_id=p.ds AND r.table_name=p.t
             WHERE r.row_state='active'
        """).execution_options(yield_per=128), {'run':run.id})
        pending, counts = [], Counter()
        insert_order = text(f'INSERT INTO {ordering} VALUES (:row_id,:group_id,:idx)')
        try:
            async for row_id, index, table, revision, raw, ref in source:
                if expected[table]['data_revision_id'] != revision:
                    raise SqlDatasetError('已交付分片的来源修订发生变化')
                group_id = digest(_match_key(decode_persisted_row(raw, ref), group_fields,
                                             plan['joint_extraction'].get('key_matching', 'trimmed')))
                pending.append({'row_id':row_id,'group_id':group_id,'idx':index})
                counts[table] += 1
                if len(pending) >= 512:
                    await db.execute(insert_order, pending)
                    pending.clear()
            if pending:
                await db.execute(insert_order, pending)
        finally:
            await source.close()
        if any(counts[table] != receipt['row_count'] for table, receipt in expected.items()):
            raise SqlDatasetError('已交付分片行数与原始回执不符')
        invalid = await db.scalar(text(f"""SELECT EXISTS(SELECT 1 FROM {ordering} o JOIN datasource_rows r ON r.id=o.row_id
            LEFT JOIN joint_preparation_groups g ON g.run_id=:run AND g.group_id=o.group_id
            AND g.status='completed' AND g.delivery->>'table_name'=r.table_name
            WHERE g.run_id IS NULL)"""), {'run':run.id})
        if invalid:
            raise SqlDatasetError('已交付成员不属于其登记的完整业务组')
        ordered = await db.stream(text(f"""SELECT r.row_data,r.source_row_ref FROM {ordering} o
            JOIN datasource_rows r ON r.id=o.row_id ORDER BY o.group_id COLLATE "C",o.idx""").execution_options(yield_per=128))
        try:
            async for raw, ref in ordered:
                rows.append(decode_persisted_row(raw, ref))
        finally:
            await ordered.close()
        if len(rows) != sum(counts.values()):
            raise SqlDatasetError('交付分片在归并过程中发生变化')
        return coverage, {'group_count':group_count,'completed_groups':group_count, 'failed_groups':0,
                          'group_issues':[], 'assembled_partitions':len(expected), 'merge_model_calls':0}
