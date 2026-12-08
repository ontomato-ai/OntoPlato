"""Emit bounded, per-class observations from actual pipeline checkpoints."""
import time


class PublicationActivity:
    def __init__(self, plan):
        self.tables = {c.get('class_name'): c.get('source_table') for c in (plan.get('ontology') or {}).get('classes', [])}
        self.previous = {}
        self.scan = None
        self.readings = {}
        self.last_stage = None
        self.last_relation_activity = (None, 0.0)

    def events(self, stage):
        table = stage.get('source_table')
        if table and table != self.scan:
            self.scan = table
            labels = [name for name, source in self.tables.items() if source == table]
            yield f"按发布血缘扫描 {table}，关联对象 {'、'.join(labels) or '见映射计划'}"
        now = time.monotonic()
        read = stage.get('source_processed_rows')
        if table and read is not None:
            last, previous = self.readings.get(table, (0, -1))
            total = stage.get('source_total_rows')
            if read != previous and (now - last >= 3 or read == total):
                self.readings[table] = (now, read)
                estimate_label = '源表预估' if stage.get('source_total_estimated') is not False else '计划读取'
                volume = f'{read:,} 行' + (f'（{estimate_label} {total:,} 行）' if total else '')
                yield f'源表 {table} · 本表已读取 {volume}'
        key = stage.get('key')
        stage_changed = key != self.last_stage
        self.last_stage = key
        substage = stage.get('relation_substage')
        last_substage, last_at = self.last_relation_activity
        relation_activity = substage and (substage != last_substage or now - last_at >= 20)
        if relation_activity:
            self.last_relation_activity = (substage, now)
        if (stage_changed or relation_activity) and stage.get('detail'):
            yield f"{stage.get('label') or key} · {stage['detail']}"
        for kind, rows in (stage.get('record_progress') or {}).items():
            for row in rows:
                name = row.get('key')
                counts = (row.get('processed'), row.get('synced'), row.get('failed'))
                key = (kind, name)
                last, previous = self.previous.get(key, (0, (0, 0, 0)))
                if counts == previous or not any(counts) or (now - last < 3 and row.get('status') != 'completed'):
                    continue
                self.previous[key] = (now, counts)
                target = f"{row.get('label') or name}（{name}）"
                source = self.tables.get(name)
                if source and kind == 'objects':
                    target = f'{source} → {target}'
                action = '对象转换' if kind == 'objects' else '关系端点解析'
                values = ['暂无回执' if n is None else f'{n:,}' for n in counts]
                yield f'{target} · {action}累计 {values[0]} · 目标已提交 {values[1]} · 失败 {values[2]}'
