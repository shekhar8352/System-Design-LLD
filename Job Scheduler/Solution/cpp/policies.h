#pragma once
// Swappable policies: when a job runs again and how retries back off.

#include <algorithm>
#include <optional>

// ---------- Schedule ----------

class Schedule {
public:
    virtual ~Schedule() = default;
    // Next executeAt after a successful run, or nullopt if the job is done.
    virtual std::optional<long> nextRun(long finishedAt) = 0;
};

class OneTime : public Schedule {
public:
    std::optional<long> nextRun(long) override { return std::nullopt; }
};

class Recurring : public Schedule {
    long interval;
public:
    explicit Recurring(long interval) : interval(interval) {}
    // Computed only after the current run finishes -> no overlapping runs.
    std::optional<long> nextRun(long finishedAt) override { return finishedAt + interval; }
};

// ---------- Retry ----------

class RetryPolicy {
protected:
    int maxRetries;
public:
    explicit RetryPolicy(int maxRetries) : maxRetries(maxRetries) {}
    virtual ~RetryPolicy() = default;
    bool canRetry(int attempts) const { return attempts - 1 < maxRetries; }  // first run is not a retry
    virtual long delay(int attempts) const = 0;
};

class FixedBackoff : public RetryPolicy {
    long d;
public:
    explicit FixedBackoff(int maxRetries = 0, long delay = 1) : RetryPolicy(maxRetries), d(delay) {}
    long delay(int) const override { return d; }
};

class ExponentialBackoff : public RetryPolicy {
    long base, cap;
public:
    ExponentialBackoff(int maxRetries, long base = 1, long cap = 60)
        : RetryPolicy(maxRetries), base(base), cap(cap) {}
    long delay(int attempts) const override { return std::min(cap, base << (attempts - 1)); }
};
