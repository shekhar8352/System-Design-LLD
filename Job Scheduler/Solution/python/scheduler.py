"""
Two heaps:
  timer_heap : PENDING jobs ordered by executeAt (not due yet)
  ready_heap : due jobs ordered by SchedulingPolicy
Jobs waiting on deps are in neither; they join timer_heap once unblocked.
Stale heap entries (cancelled / re-queued jobs) are skipped via job.version.

Decisions:
  - A dependency may be a job not submitted yet (the dependent just waits).
  - A dependency counts as satisfied after its first successful run.
  - Permanent failure or cancel of a job cancels all its pending dependents.
"""

import heapq
from collections import deque
from itertools import count

from dependency_graph import DependencyGraph
from models import ExecutionRecord, Job, JobOutcome, JobStatus, SchedulerError
from policies import FixedBackoff, OneTime, PriorityPolicy

S = JobStatus


class Scheduler:
    def __init__(self, clock, policy=None, max_jobs_per_tick=None):
        self.clock = clock
        self.policy = policy or PriorityPolicy()
        self.max_jobs_per_tick = max_jobs_per_tick
        self.jobs = {}
        self.graph = DependencyGraph()
        self.timer_heap = []
        self.ready_heap = []
        self.history = []
        self.seq = count()

    # ---------- public API ----------

    def submit(self, job_id, execute_at, priority=0, dependencies=(), work=None,
               schedule=None, retry_policy=None):
        if job_id in self.jobs:
            raise SchedulerError(f"duplicate job {job_id}")
        if self.graph.has_cycle(job_id, dependencies):
            raise SchedulerError(f"cycle detected submitting {job_id}")
        for d in dependencies:
            if d in self.jobs and self.jobs[d].status in (S.CANCELLED, S.FAILED):
                raise SchedulerError(f"{job_id} depends on dead job {d}")

        job = Job(job_id, execute_at, priority, dependencies, work or (lambda: True),
                  schedule or OneTime(), retry_policy or FixedBackoff(), next(self.seq))
        unmet = sum(1 for d in dependencies
                    if not (d in self.jobs and self.jobs[d].completed_once))
        self.graph.add(job_id, dependencies, unmet)
        self.jobs[job_id] = job
        if unmet == 0:
            job.move_to(S.PENDING)
            self._push_timer(job)
        print(f"submit {job_id} -> {job.status.value}")
        return job

    def cancel(self, job_id):
        job = self.jobs[job_id]
        if job.status not in (S.PENDING, S.WAITING_ON_DEPS):
            raise SchedulerError(f"cannot cancel {job_id}: {job.status.value}")
        return self._cascade_cancel(job_id, include_self=True)

    def tick(self):
        return self.run_due_jobs(self.clock.now())

    def run_due_jobs(self, now):
        ran = []
        self._promote_due(now)
        while self.ready_heap:
            if self.max_jobs_per_tick and len(ran) == self.max_jobs_per_tick:
                break
            _, job_id, version = heapq.heappop(self.ready_heap)
            job = self.jobs[job_id]
            if job.version != version or job.status != S.PENDING:
                continue
            ran.append(self._run(job, now))
            self._promote_due(now)   # jobs unblocked this tick may run now
        return ran

    def status(self, job_id):
        return self.jobs[job_id].status

    def get_history(self, job_id=None):
        return [r for r in self.history if job_id in (None, r.job_id)]

    # ---------- execution ----------

    def _run(self, job, now):
        job.move_to(S.RUNNING)
        job.attempts += 1
        try:
            ok = job.work()
        except Exception:
            ok = False
        rec = ExecutionRecord(job.id, job.attempts, now, now,
                              JobOutcome.SUCCESS if ok else JobOutcome.FAILURE)
        self.history.append(rec)
        print(f"  t={now} run {rec}")
        if ok:
            self._on_success(job, now)
        else:
            self._on_failure(job, now)
        return rec

    def _on_success(self, job, now):
        job.move_to(S.COMPLETED)
        first_time = not job.completed_once
        job.completed_once = True

        nxt = job.schedule.next_run(now)
        if nxt is not None:                        # recurring
            job.move_to(S.PENDING)
            job.execute_at, job.attempts = nxt, 0
            self._push_timer(job)

        if first_time:
            for child_id in self.graph.on_completed(job.id):
                child = self.jobs[child_id]
                if child.status == S.WAITING_ON_DEPS:
                    child.move_to(S.PENDING)
                    self._push_timer(child)

    def _on_failure(self, job, now):
        job.move_to(S.FAILED)
        if job.retry_policy.can_retry(job.attempts):
            job.move_to(S.PENDING)
            job.execute_at = now + job.retry_policy.delay(job.attempts)
            self._push_timer(job)
            print(f"    {job.id} retry at t={job.execute_at}")
        else:
            print(f"    {job.id} failed permanently")
            self._cascade_cancel(job.id, include_self=False)

    def _cascade_cancel(self, root, include_self):
        cancelled, q, seen = [], deque([root]), {root}
        while q:
            cur = self.jobs.get(q.popleft())
            if cur is None:
                continue
            if cur.id != root or include_self:
                if cur.status not in (S.PENDING, S.WAITING_ON_DEPS):
                    continue                       # already finished
                cur.move_to(S.CANCELLED)
                cancelled.append(cur.id)
            for child in self.graph.dependents[cur.id]:
                if child not in seen:
                    seen.add(child)
                    q.append(child)
        if cancelled:
            print(f"    cancelled {cancelled}")
        return cancelled

    # ---------- heaps ----------

    def _push_timer(self, job):
        job.version += 1
        heapq.heappush(self.timer_heap, (job.execute_at, job.seq, job.id, job.version))

    def _promote_due(self, now):
        while self.timer_heap and self.timer_heap[0][0] <= now:
            _, _, job_id, version = heapq.heappop(self.timer_heap)
            job = self.jobs[job_id]
            if job.version == version and job.status == S.PENDING:
                heapq.heappush(self.ready_heap, (self.policy.key(job), job_id, version))
