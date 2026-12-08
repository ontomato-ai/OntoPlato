"""DAG 与内置同步的持久父子关系；创建和取消共用父任务锁。"""
from __future__ import annotations


def start_child(connection_factory, job, node_id: str, template_run_id: int, owner: str) -> int:
    from .onn_jobs import clone_frozen_run
    with connection_factory() as conn:
        parent = conn.execute("""select id from execution_tasks where id=? and project_id=?
            and status='running' and lease_owner=? and lease_until>now() for update""",
            (job['id'],job['project_id'],owner)).fetchone()
        if not parent:
            raise RuntimeError('父任务已取消或租约失效，禁止启动子同步')
        existing = conn.execute('select run_id from execution_task_children where task_id=? and node_id=?',
                                (job['id'],node_id)).fetchone()
        if existing:
            return int(existing['run_id'])
        run_id = clone_frozen_run(connection_factory, int(job['project_id']), template_run_id, connection=conn)
        conn.execute('insert into execution_task_children(task_id,node_id,run_id) values (?,?,?)',
                     (job['id'],node_id,run_id))
        return run_id


def cancel_children(conn, task_id: str) -> None:
    """只取消该父任务创建的运行，保留已提交批次、结果和原模板运行。"""
    runs = conn.execute("""update onn_sync_runs set status='cancelled',updated_at=now(),completed_at=now(),
        error_message='父 DAG 已取消或执行中断；已提交批次保留'
        where id in (select run_id from execution_task_children where task_id=?)
        and status in ('pending','running') returning id""",(task_id,)).fetchall()
    for run in runs:
        conn.execute("""update onn_sync_run_steps set status='cancelled',updated_at=now()
            where run_id=? and status in ('pending','running')""",(run['id'],))
        conn.execute("""update onn_execution_jobs set status='cancelled',lease_owner=null,lease_until=null
            where run_id=? and status in ('queued','running')""",(run['id'],))
