#pragma once

#include <functional>
#include <map>
#include <memory>
#include <set>
#include <stdexcept>
#include <string>
#include <vector>

#include "policies.h"

enum class JobStatus { PENDING, WAITING_ON_DEPS, RUNNING, COMPLETED, FAILED, CANCELLED };
enum class JobOutcome { SUCCESS, FAILURE };

inline std::string toString(JobStatus s) {
    switch (s) {
        case JobStatus::PENDING:         return "PENDING";
        case JobStatus::WAITING_ON_DEPS: return "WAITING_ON_DEPS";
        case JobStatus::RUNNING:         return "RUNNING";
        case JobStatus::COMPLETED:       return "COMPLETED";
        case JobStatus::FAILED:          return "FAILED";
        case JobStatus::CANCELLED:       return "CANCELLED";
    }
    return "?";
}

struct SchedulerError : std::runtime_error {
    using std::runtime_error::runtime_error;
};

using Work = std::function<bool()>;  // returns true on success

struct Job {
    std::string id;
    long executeAt;
    int priority;
    std::vector<std::string> dependencies;
    Work work;
    std::shared_ptr<Schedule> schedule;
    std::shared_ptr<RetryPolicy> retryPolicy;
    long seq;                    // submission order, for FIFO ties
    int attempts = 0;
    bool completedOnce = false;
    JobStatus status = JobStatus::WAITING_ON_DEPS;
    int version = 0;             // bumped on enqueue -> lazy heap deletion

    void moveTo(JobStatus next) {
        // FAILED -> PENDING is a retry, COMPLETED -> PENDING a recurring re-run.
        static const std::map<JobStatus, std::set<JobStatus>> transitions = {
            {JobStatus::WAITING_ON_DEPS, {JobStatus::PENDING, JobStatus::CANCELLED}},
            {JobStatus::PENDING,         {JobStatus::RUNNING, JobStatus::CANCELLED}},
            {JobStatus::RUNNING,         {JobStatus::COMPLETED, JobStatus::FAILED}},
            {JobStatus::FAILED,          {JobStatus::PENDING}},
            {JobStatus::COMPLETED,       {JobStatus::PENDING}},
            {JobStatus::CANCELLED,       {}},
        };
        if (!transitions.at(status).count(next))
            throw SchedulerError(id + ": illegal transition " + toString(status) + " -> " + toString(next));
        status = next;
    }
};

struct ExecutionRecord {
    std::string jobId;
    int attempt;
    long start, end;
    JobOutcome outcome;

    std::string str() const {
        return jobId + " attempt=" + std::to_string(attempt) + " start=" + std::to_string(start) +
               " end=" + std::to_string(end) + (outcome == JobOutcome::SUCCESS ? " SUCCESS" : " FAILURE");
    }
};
