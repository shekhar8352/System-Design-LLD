"""Step-by-step dry run of the job scheduler.  Run: python3 dry_run.py

After every action it prints the scheduler's internal state, the way you would
walk an interviewer through it on a whiteboard:
  - every job: status, executeAt, priority, attempts, unmet dependency count
  - timer heap: PENDING jobs waiting for their time, in pop order
  - history: execution records added by the step
"""

import heapq

from clock import FakeClock
from models import JobStatus, SchedulerError
from policies import FixedBackoff, Recurring
from scheduler import Scheduler


def outcomes(*results):
    """Work that returns the given results in order, then True."""
    it = iter(results)
    return lambda: next(it, True)


class DryRun:
    def __init__(self, title, **scheduler_args):
        self.clock = FakeClock()
        self.s = Scheduler(self.clock, **scheduler_args)
        self.step_no = 0
        self.seen_history = 0
        print("\n" + "#" * 72)
        print(f"# {title}")
        print("#" * 72)

    def step(self, description, action, note=None):
        self.step_no += 1
        print(f"\n--- Step {self.step_no}: {description}")
        try:
            action()
        except SchedulerError as e:
            print(f"  REJECTED: {e}")
        if note:
            print(f"  Note: {note}")
        self.show_state()

    def tick_at(self, t):
        def action():
            self.clock.set(t)
            ran = self.s.tick()
            if not ran:
                print(f"  t={t} nothing due")
        return action

    def show_state(self):
        s = self.s
        print("  Jobs:")
        print(f"    {'id':<10}{'status':<17}{'executeAt':>9}{'prio':>6}{'attempts':>10}{'unmet deps':>12}")
        for job in sorted(s.jobs.values(), key=lambda j: j.seq):
            print(f"    {job.id:<10}{job.status.value:<17}{job.execute_at:>9}{job.priority:>6}"
                  f"{job.attempts:>10}{s.graph.unmet[job.id]:>12}")

        # Only live heap entries (stale ones are skipped lazily by the scheduler).
        live = [e for e in s.timer_heap
                if s.jobs[e[2]].version == e[3] and s.jobs[e[2]].status == JobStatus.PENDING]
        order = [f"{job_id}@t={at}" for at, _, job_id, _ in heapq.nsmallest(len(live), live)]
        print(f"  Timer heap: {', '.join(order) or '(empty)'}")

        new = s.history[self.seen_history:]
        self.seen_history = len(s.history)
        if new:
            print("  New history:")
            for rec in new:
                print(f"    {rec}")


def problem_statement_walkthrough():
    d = DryRun("Dry run 1: example from PROBLEM.md")
    s = d.s
    d.step("submit J1 (executeAt=5, prio=1)", lambda: s.submit("J1", 5, priority=1))
    d.step("submit J2 (executeAt=5, prio=3)", lambda: s.submit("J2", 5, priority=3))
    d.step("submit J3 (executeAt=0, prio=2, deps=[J1]); work fails once, retry delay 2",
           lambda: s.submit("J3", 0, priority=2, dependencies=["J1"], work=outcomes(False),
                            retry_policy=FixedBackoff(max_retries=2, delay=2)),
           note="J3 is WAITING_ON_DEPS, so it is NOT in the timer heap.")

    d.step("tick at t=3 (nothing is due yet)", d.tick_at(3))
    d.step("tick at t=5: J2 (prio 3) before J1 (prio 1); J1 unblocks J3, which runs "
           "in the same tick and fails", d.tick_at(5))
    d.step("tick at t=6: J3's retry is due at t=7", d.tick_at(6))
    d.step("tick at t=7: J3 attempt 2 succeeds", d.tick_at(7))
    d.step("submit J4 (deps=[J5]); J5 is not submitted yet, so J4 waits",
           lambda: s.submit("J4", 0, dependencies=["J5"]))
    d.step("submit J5 (deps=[J4]) -> J5 -> J4 -> J5 is a cycle",
           lambda: s.submit("J5", 0, dependencies=["J4"]))


def cascade_and_recurring_walkthrough():
    d = DryRun("Dry run 2: permanent failure cascade, user cancel, recurring job")
    s = d.s
    d.step("submit BUILD (t=1), always fails, 1 retry with delay 1",
           lambda: s.submit("BUILD", 1, work=outcomes(False, False),
                            retry_policy=FixedBackoff(max_retries=1, delay=1)))
    d.step("submit TEST (deps=[BUILD])", lambda: s.submit("TEST", 0, dependencies=["BUILD"]))
    d.step("submit DEPLOY (deps=[TEST])", lambda: s.submit("DEPLOY", 0, dependencies=["TEST"]))
    d.step("submit HEARTBEAT (t=0, prio=5, every 10)",
           lambda: s.submit("HEARTBEAT", 0, priority=5, schedule=Recurring(10)))
    d.step("submit REPORT (t=20, deps=[HEARTBEAT])",
           lambda: s.submit("REPORT", 20, dependencies=["HEARTBEAT"]))

    d.step("tick at t=0: HEARTBEAT runs, next run at t=10; REPORT unblocked but due at t=20",
           d.tick_at(0))
    d.step("tick at t=1: BUILD fails, retry at t=2", d.tick_at(1))
    d.step("tick at t=2: BUILD fails again -> FAILED; TEST and DEPLOY cancelled",
           d.tick_at(2))
    d.step("tick at t=10: HEARTBEAT second run", d.tick_at(10))
    d.step("user cancels REPORT before it runs", lambda: s.cancel("REPORT"))
    d.step("user tries to cancel BUILD, which already FAILED", lambda: s.cancel("BUILD"))
    d.step("tick at t=20: only HEARTBEAT runs; REPORT was cancelled", d.tick_at(20))


if __name__ == "__main__":
    problem_statement_walkthrough()
    cascade_and_recurring_walkthrough()
