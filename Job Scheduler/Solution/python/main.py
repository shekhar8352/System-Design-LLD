"""Job Scheduler with Dependencies & Priorities.  Run: python3 main.py"""

from clock import FakeClock
from models import JobStatus, SchedulerError
from policies import ExponentialBackoff, FixedBackoff, Recurring
from scheduler import Scheduler


def outcomes(*results):
    """Work that returns the given results in order, then True."""
    it = iter(results)
    return lambda: next(it, True)


def problem_example():
    print("\n=== Problem example ===")
    clock = FakeClock()
    s = Scheduler(clock)
    s.submit("J1", 5, priority=1)
    s.submit("J2", 5, priority=3)
    s.submit("J3", 0, priority=2, dependencies=["J1"],
             work=outcomes(False), retry_policy=FixedBackoff(max_retries=2, delay=2))

    clock.set(5)
    assert [r.job_id for r in s.tick()] == ["J2", "J1", "J3"]
    clock.set(7)
    s.tick()
    assert s.status("J3") == JobStatus.COMPLETED

    s.submit("J4", 0, dependencies=["J5"])
    try:
        s.submit("J5", 0, dependencies=["J4"])
    except SchedulerError as e:
        print("REJECTED:", e)


def cascading_cancel():
    print("\n=== Cascading cancel ===")
    clock = FakeClock()
    s = Scheduler(clock)
    s.submit("A", 1, work=outcomes(False, False), retry_policy=FixedBackoff(1, 1))
    s.submit("B", 0, dependencies=["A"])
    s.submit("C", 0, dependencies=["B"])
    clock.set(1); s.tick()
    clock.set(2); s.tick()
    assert s.status("B") == s.status("C") == JobStatus.CANCELLED

    s.submit("X", 10)
    s.submit("Y", 10, dependencies=["X"])
    assert s.cancel("X") == ["X", "Y"]


def recurring_and_worker_limit():
    print("\n=== Recurring + max 2 jobs per tick ===")
    clock = FakeClock()
    s = Scheduler(clock, max_jobs_per_tick=2)
    s.submit("HEARTBEAT", 0, priority=5, schedule=Recurring(30))
    s.submit("LOW1", 0)
    s.submit("LOW2", 0)
    assert [r.job_id for r in s.tick()] == ["HEARTBEAT", "LOW1"]
    clock.set(1)
    assert [r.job_id for r in s.tick()] == ["LOW2"]
    for t in (30, 60):
        clock.set(t)
        s.tick()
    assert [r.start for r in s.get_history("HEARTBEAT")] == [0, 30, 60]


def exponential_backoff():
    print("\n=== Exponential backoff ===")
    clock = FakeClock()
    s = Scheduler(clock)
    s.submit("FLAKY", 0, work=outcomes(False, False, False),
             retry_policy=ExponentialBackoff(max_retries=3, base=2))
    for t in range(20):
        clock.set(t)
        s.tick()
    assert [r.start for r in s.get_history("FLAKY")] == [0, 2, 6, 14]


if __name__ == "__main__":
    problem_example()
    cascading_cancel()
    recurring_and_worker_limit()
    exponential_backoff()
    print("\nAll scenarios passed.")
