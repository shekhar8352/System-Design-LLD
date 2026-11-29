"""Swappable policies: when a job runs again, how retries back off,
and how the ready queue is ordered."""

from abc import ABC, abstractmethod


# ---------- Schedule ----------

class Schedule(ABC):
    @abstractmethod
    def next_run(self, finished_at):
        """Next executeAt after a successful run, or None."""


class OneTime(Schedule):
    def next_run(self, finished_at):
        return None


class Recurring(Schedule):
    # Next run is computed only after the current one finishes -> no overlap.
    def __init__(self, interval):
        self.interval = interval

    def next_run(self, finished_at):
        return finished_at + self.interval


# ---------- Retry ----------

class RetryPolicy(ABC):
    def __init__(self, max_retries):
        self.max_retries = max_retries

    def can_retry(self, attempts):
        return attempts - 1 < self.max_retries   # first run is not a retry

    @abstractmethod
    def delay(self, attempts):
        pass


class FixedBackoff(RetryPolicy):
    def __init__(self, max_retries=0, delay=1):
        super().__init__(max_retries)
        self._delay = delay

    def delay(self, attempts):
        return self._delay


class ExponentialBackoff(RetryPolicy):
    def __init__(self, max_retries, base=1, cap=60):
        super().__init__(max_retries)
        self.base, self.cap = base, cap

    def delay(self, attempts):
        return min(self.cap, self.base * 2 ** (attempts - 1))


# ---------- Ready-queue ordering ----------

class SchedulingPolicy(ABC):
    @abstractmethod
    def key(self, job):
        """Smaller key runs first."""


class PriorityPolicy(SchedulingPolicy):
    # Higher priority, then earlier executeAt, then FIFO by submission.
    def key(self, job):
        return (-job.priority, job.execute_at, job.seq)
