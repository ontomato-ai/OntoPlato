"""复用现有 Celery 应用；由 integrator 加入 include 与 beat schedule。"""
import asyncio
from services.tasks.celery_app import celery_app


async def _reconcile():
    from app.database import AsyncSessionLocal
    from services.ontology_package.import_runs import reconcile_import_runs
    async with AsyncSessionLocal() as db:
        return await reconcile_import_runs(db, celery_app)


async def _execute(run_id, task_id):
    from app.database import AsyncSessionLocal
    from services.ontology_package.import_runs import execute_import_run
    async with AsyncSessionLocal() as db:
        return await execute_import_run(db, run_id=run_id, task_id=task_id)


if celery_app is not None:
    @celery_app.task(name="datagov.ontology.package.reconcile_import_runs", acks_late=True)
    def reconcile_import_runs_task():
        return asyncio.run(_reconcile())

    @celery_app.task(bind=True, name="datagov.ontology.package.rebuild_run", acks_late=True,
                     reject_on_worker_lost=True, soft_time_limit=1500, time_limit=1560)
    def rebuild_import_run_task(self, run_id):
        return asyncio.run(_execute(str(run_id), str(self.request.id)))
