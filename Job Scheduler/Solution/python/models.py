from dataclasses import dataclass
from enum import Enum


class JobStatus(Enum):
    PENDING = "PENDING"
    WAITING_ON_DEPS = "WAITING_ON_DEPS"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class JobOutcome(Enum):
    SUCCESS = "SUCCESS"
    FAILURE = "FAILURE"


class SchedulerError(Exception):
    pass


# Legal state transitions. FAILED -> PENDING is a retry,
# COMPLETED -> PENDING is the next occurrence of a recurring job.
TRANSITIONS = {
    JobStatus.WAITING_ON_DEPS: {JobStatus.PENDING, JobStatus.CANCELLED},
    JobStatus.PENDING: {JobStatus.RUNNING, JobStatus.CANCELLED},
    JobStatus.RUNNING: {JobStatus.COMPLETED, JobStatus.FAILED},
    JobStatus.FAILED: {JobStatus.PENDING},
    JobStatus.COMPLETED: {JobStatus.PENDING},
    JobStatus.CANCELLED: set(),
}


class Job:
    def __init__(self, job_id, execute_at, priority, dependencies, work,
                 schedule, retry_policy, seq):
        self.id = job_id
        self.execute_at = execute_at
        self.priority = priority
        self.dependencies = list(dependencies)
        self.work = work                  # callable -> bool (success?)
        self.schedule = schedule
        self.retry_policy = retry_policy
        self.seq = seq                    # submission order, for FIFO ties
        self.attempts = 0
        self.completed_once = False
        self.status = JobStatus.WAITING_ON_DEPS
        self.version = 0                  # bumped on enqueue -> lazy heap deletion

    def move_to(self, status):
        if status not in TRANSITIONS[self.status]:
            raise SchedulerError(
                f"{self.id}: illegal transition {self.status.value} -> {status.value}")
        self.status = status


@dataclass
class ExecutionRecord:
    job_id: str
    attempt: int
    start: int
    end: int
    outcome: JobOutcome

    def __str__(self):
        return (f"{self.job_id} attempt={self.attempt} start={self.start} "
                f"end={self.end} {self.outcome.value}")
