"""Tests for the job scheduler.  Run: python3 test_scheduler.py  (or python3 -m unittest -v)"""

import contextlib
import io
import unittest

from clock import FakeClock
from models import Job, JobOutcome, JobStatus, SchedulerError
from policies import ExponentialBackoff, FixedBackoff, OneTime, Recurring
from scheduler import Scheduler

S = JobStatus


def outcomes(*results):
    """Work that returns the given results in order, then True."""
    it = iter(results)
    return lambda: next(it, True)


class SchedulerTestCase(unittest.TestCase):
    def setUp(self):
        # The scheduler prints a trace; keep test output clean.
        self._quiet = contextlib.redirect_stdout(io.StringIO())
        self._quiet.__enter__()
        self.clock = FakeClock()
        self.s = Scheduler(self.clock)

    def tearDown(self):
        self._quiet.__exit__(None, None, None)

    def tick_at(self, t):
        self.clock.set(t)
        return [r.job_id for r in self.s.tick()]


class TestOrdering(SchedulerTestCase):
    def test_does_not_run_before_execute_at(self):
        self.s.submit("A", 5)
        self.assertEqual(self.tick_at(4), [])
        self.assertEqual(self.tick_at(5), ["A"])

    def test_higher_priority_first(self):
        self.s.submit("LOW", 0, priority=1)
        self.s.submit("HIGH", 0, priority=9)
        self.assertEqual(self.tick_at(0), ["HIGH", "LOW"])

    def test_equal_priority_earlier_execute_at_first(self):
        self.s.submit("LATE", 3)
        self.s.submit("EARLY", 1)
        self.assertEqual(self.tick_at(5), ["EARLY", "LATE"])

    def test_full_tie_is_fifo_by_submission(self):
        for name in ("A", "B", "C"):
            self.s.submit(name, 0)
        self.assertEqual(self.tick_at(0), ["A", "B", "C"])

    def test_problem_statement_example(self):
        self.s.submit("J1", 5, priority=1)
        self.s.submit("J2", 5, priority=3)
        self.s.submit("J3", 0, priority=2, dependencies=["J1"],
                      work=outcomes(False), retry_policy=FixedBackoff(2, delay=2))
        self.assertEqual(self.s.status("J3"), S.WAITING_ON_DEPS)
        self.assertEqual(self.tick_at(5), ["J2", "J1", "J3"])
        self.assertEqual(self.s.status("J3"), S.PENDING)
        self.assertEqual(self.tick_at(6), [])
        self.assertEqual(self.tick_at(7), ["J3"])
        self.assertEqual(self.s.status("J3"), S.COMPLETED)

    def test_worker_limit_carries_leftovers_to_next_tick(self):
        s = Scheduler(self.clock, max_jobs_per_tick=2)
        for name in ("A", "B", "C"):
            s.submit(name, 0)
        self.assertEqual([r.job_id for r in s.tick()], ["A", "B"])
        self.assertEqual(s.status("C"), S.PENDING)
        self.assertEqual([r.job_id for r in s.tick()], ["C"])


class TestDependencies(SchedulerTestCase):
    def test_waits_until_dependency_completes(self):
        self.s.submit("A", 10)
        self.s.submit("B", 0, dependencies=["A"])
        self.assertEqual(self.tick_at(5), [])
        self.assertEqual(self.s.status("B"), S.WAITING_ON_DEPS)
        self.assertEqual(self.tick_at(10), ["A", "B"])  # unblocked in the same tick

    def test_unblocked_job_still_respects_its_own_execute_at(self):
        self.s.submit("A", 0)
        self.s.submit("B", 8, dependencies=["A"])
        self.assertEqual(self.tick_at(0), ["A"])
        self.assertEqual(self.s.status("B"), S.PENDING)
        self.assertEqual(self.tick_at(8), ["B"])

    def test_needs_all_dependencies(self):
        self.s.submit("A", 0)
        self.s.submit("B", 5)
        self.s.submit("C", 0, dependencies=["A", "B"])
        self.assertEqual(self.tick_at(0), ["A"])
        self.assertEqual(self.s.status("C"), S.WAITING_ON_DEPS)
        self.assertEqual(self.tick_at(5), ["B", "C"])

    def test_dependency_already_completed_is_satisfied(self):
        self.s.submit("A", 0)
        self.tick_at(0)
        self.s.submit("B", 1, dependencies=["A"])
        self.assertEqual(self.s.status("B"), S.PENDING)

    def test_dependency_not_yet_submitted(self):
        self.s.submit("B", 0, dependencies=["A"])
        self.assertEqual(self.tick_at(0), [])
        self.s.submit("A", 1)
        self.assertEqual(self.tick_at(1), ["A", "B"])

    def test_recurring_dependency_satisfied_after_first_run(self):
        self.s.submit("R", 0, schedule=Recurring(10))
        self.s.submit("D", 0, dependencies=["R"])
        self.assertEqual(self.tick_at(0), ["R", "D"])


class TestValidation(SchedulerTestCase):
    def test_duplicate_id_rejected(self):
        self.s.submit("A", 0)
        with self.assertRaises(SchedulerError):
            self.s.submit("A", 1)

    def test_self_dependency_rejected(self):
        with self.assertRaises(SchedulerError):
            self.s.submit("A", 0, dependencies=["A"])

    def test_two_job_cycle_rejected(self):
        self.s.submit("J4", 0, dependencies=["J5"])
        with self.assertRaises(SchedulerError):
            self.s.submit("J5", 0, dependencies=["J4"])
        self.assertNotIn("J5", self.s.jobs)  # rejected job is not registered

    def test_longer_cycle_rejected(self):
        self.s.submit("A", 0, dependencies=["B"])
        self.s.submit("B", 0, dependencies=["C"])
        with self.assertRaises(SchedulerError):
            self.s.submit("C", 0, dependencies=["A"])

    def test_diamond_is_not_a_cycle(self):
        self.s.submit("A", 0)
        self.s.submit("B", 0, dependencies=["A"])
        self.s.submit("C", 0, dependencies=["A"])
        self.s.submit("D", 0, dependencies=["B", "C"])
        self.assertEqual(self.tick_at(0), ["A", "B", "C", "D"])

    def test_depending_on_cancelled_job_rejected(self):
        self.s.submit("A", 5)
        self.s.cancel("A")
        with self.assertRaises(SchedulerError):
            self.s.submit("B", 0, dependencies=["A"])


class TestRetries(SchedulerTestCase):
    def test_fixed_backoff_then_success(self):
        self.s.submit("A", 0, work=outcomes(False, False),
                      retry_policy=FixedBackoff(max_retries=2, delay=3))
        for t in range(10):
            self.tick_at(t)
        hist = self.s.get_history("A")
        self.assertEqual([r.start for r in hist], [0, 3, 6])
        self.assertEqual([r.attempt for r in hist], [1, 2, 3])
        self.assertEqual([r.outcome for r in hist],
                         [JobOutcome.FAILURE, JobOutcome.FAILURE, JobOutcome.SUCCESS])
        self.assertEqual(self.s.status("A"), S.COMPLETED)

    def test_no_retries_by_default(self):
        self.s.submit("A", 0, work=outcomes(False))
        self.tick_at(0)
        self.assertEqual(self.s.status("A"), S.FAILED)
        self.assertEqual(self.tick_at(100), [])

    def test_retries_exhausted_is_failed(self):
        self.s.submit("A", 0, work=outcomes(False, False, False),
                      retry_policy=FixedBackoff(max_retries=2, delay=1))
        for t in range(10):
            self.tick_at(t)
        self.assertEqual(len(self.s.get_history("A")), 3)
        self.assertEqual(self.s.status("A"), S.FAILED)

    def test_exponential_backoff(self):
        self.s.submit("A", 0, work=outcomes(False, False, False),
                      retry_policy=ExponentialBackoff(max_retries=3, base=2))
        for t in range(20):
            self.tick_at(t)
        self.assertEqual([r.start for r in self.s.get_history("A")], [0, 2, 6, 14])

    def test_exponential_backoff_is_capped(self):
        policy = ExponentialBackoff(max_retries=10, base=1, cap=5)
        self.assertEqual([policy.delay(n) for n in range(1, 6)], [1, 2, 4, 5, 5])

    def test_exception_counts_as_failure(self):
        def boom():
            raise RuntimeError("boom")
        self.s.submit("A", 0, work=boom)
        self.tick_at(0)
        self.assertEqual(self.s.status("A"), S.FAILED)
        self.assertEqual(self.s.get_history("A")[0].outcome, JobOutcome.FAILURE)


class TestCancellation(SchedulerTestCase):
    def test_cancel_pending_job(self):
        self.s.submit("A", 5)
        self.assertEqual(self.s.cancel("A"), ["A"])
        self.assertEqual(self.tick_at(5), [])
        self.assertEqual(self.s.status("A"), S.CANCELLED)

    def test_cancel_cascades_to_transitive_dependents(self):
        self.s.submit("A", 5)
        self.s.submit("B", 0, dependencies=["A"])
        self.s.submit("C", 0, dependencies=["B"])
        self.s.submit("OTHER", 5)
        self.assertEqual(self.s.cancel("A"), ["A", "B", "C"])
        self.assertEqual(self.tick_at(5), ["OTHER"])

    def test_cancel_job_waiting_on_retry(self):
        self.s.submit("A", 0, work=outcomes(False), retry_policy=FixedBackoff(1, delay=5))
        self.tick_at(0)
        self.s.cancel("A")
        self.assertEqual(self.tick_at(5), [])

    def test_cannot_cancel_completed_job(self):
        self.s.submit("A", 0)
        self.tick_at(0)
        with self.assertRaises(SchedulerError):
            self.s.cancel("A")

    def test_cannot_cancel_running_job(self):
        errors = []

        def cancel_self():
            try:
                self.s.cancel("A")
            except SchedulerError as e:
                errors.append(e)
            return True

        self.s.submit("A", 0, work=cancel_self)
        self.tick_at(0)
        self.assertEqual(len(errors), 1)
        self.assertEqual(self.s.status("A"), S.COMPLETED)

    def test_permanent_failure_cancels_dependents(self):
        self.s.submit("A", 0, work=outcomes(False))
        self.s.submit("B", 0, dependencies=["A"])
        self.s.submit("C", 0, dependencies=["B"])
        self.tick_at(0)
        self.assertEqual(self.s.status("A"), S.FAILED)
        self.assertEqual(self.s.status("B"), S.CANCELLED)
        self.assertEqual(self.s.status("C"), S.CANCELLED)

    def test_failure_does_not_cancel_already_completed_dependents(self):
        self.s.submit("R", 0, schedule=Recurring(10), work=outcomes(True, False))
        self.s.submit("D", 0, dependencies=["R"])
        self.tick_at(0)   # R and D both succeed
        self.tick_at(10)  # R fails permanently
        self.assertEqual(self.s.status("R"), S.FAILED)
        self.assertEqual(self.s.status("D"), S.COMPLETED)


class TestRecurring(SchedulerTestCase):
    def test_runs_every_interval(self):
        self.s.submit("R", 0, schedule=Recurring(30))
        for t in (0, 15, 30, 59, 60):
            self.tick_at(t)
        self.assertEqual([r.start for r in self.s.get_history("R")], [0, 30, 60])
        self.assertEqual(self.s.status("R"), S.PENDING)

    def test_next_run_counted_from_actual_finish(self):
        self.s.submit("R", 0, schedule=Recurring(10))
        self.tick_at(0)
        self.tick_at(13)  # ticked late
        self.assertEqual(self.tick_at(20), [])
        self.assertEqual(self.tick_at(23), ["R"])

    def test_attempts_reset_after_success(self):
        self.s.submit("R", 0, schedule=Recurring(10), work=outcomes(False, True, False),
                      retry_policy=FixedBackoff(1, delay=1))
        for t in range(0, 15):
            self.tick_at(t)
        self.assertEqual([r.attempt for r in self.s.get_history("R")], [1, 2, 1, 2])

    def test_can_cancel_between_occurrences(self):
        self.s.submit("R", 0, schedule=Recurring(10))
        self.tick_at(0)
        self.s.cancel("R")
        self.assertEqual(self.tick_at(10), [])


class TestJobStateMachine(unittest.TestCase):
    def make_job(self):
        return Job("X", 0, 0, [], lambda: True, OneTime(), FixedBackoff(), 0)

    def test_legal_path(self):
        job = self.make_job()
        for status in (S.PENDING, S.RUNNING, S.FAILED, S.PENDING, S.RUNNING, S.COMPLETED):
            job.move_to(status)
        self.assertEqual(job.status, S.COMPLETED)

    def test_illegal_transitions(self):
        job = self.make_job()
        with self.assertRaises(SchedulerError):
            job.move_to(S.RUNNING)  # WAITING_ON_DEPS -> RUNNING
        job.move_to(S.CANCELLED)
        with self.assertRaises(SchedulerError):
            job.move_to(S.PENDING)  # CANCELLED is terminal


class TestHistory(SchedulerTestCase):
    def test_history_filters_by_job(self):
        self.s.submit("A", 0)
        self.s.submit("B", 0)
        self.tick_at(0)
        self.assertEqual(len(self.s.get_history()), 2)
        self.assertEqual([r.job_id for r in self.s.get_history("B")], ["B"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
