#pragma once
// Orders the ready queue (Strategy pattern). Smaller key runs first.

#include <tuple>

#include "models.h"

using Key = std::tuple<long, long, long>;

class SchedulingPolicy {
public:
    virtual ~SchedulingPolicy() = default;
    virtual Key key(const Job& job) const = 0;
};

// Higher priority, then earlier executeAt, then FIFO by submission.
class PriorityPolicy : public SchedulingPolicy {
public:
    Key key(const Job& job) const override { return {-job.priority, job.executeAt, job.seq}; }
};
