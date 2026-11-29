from abc import ABC, abstractmethod


class Clock(ABC):
    @abstractmethod
    def now(self):
        pass


class FakeClock(Clock):
    def __init__(self, start=0):
        self.t = start

    def now(self):
        return self.t

    def set(self, t):
        self.t = t
