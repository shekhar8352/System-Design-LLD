// Job Scheduler with Dependencies & Priorities (C++)
//
// Build & run:
//   g++ -std=c++17 -Wall -Wextra main.cpp -o job_scheduler && ./job_scheduler

#include <cassert>
#include <iostream>

#include "clock.h"
#include "scheduler.h"

// Work that returns the given results in order, then true.
Work outcomes(std::vector<bool> results) {
    auto idx = std::make_shared<size_t>(0);
    return [results, idx] { return *idx < results.size() ? results[(*idx)++] : true; };
}

std::vector<std::string> ids(const std::vector<ExecutionRecord>& recs) {
    std::vector<std::string> out;
    for (const auto& r : recs) out.push_back(r.jobId);
    return out;
}

std::vector<long> starts(const std::vector<ExecutionRecord>& recs) {
    std::vector<long> out;
    for (const auto& r : recs) out.push_back(r.start);
    return out;
}

void problemExample() {
    std::cout << "\n=== Problem example ===\n";
    FakeClock clock;
    Scheduler s(clock);
    s.submit("J1", 5, 1);
    s.submit("J2", 5, 3);
    s.submit("J3", 0, 2, {"J1"}, outcomes({false}), nullptr, std::make_shared<FixedBackoff>(2, 2));

    clock.set(5);
    assert((ids(s.tick()) == std::vector<std::string>{"J2", "J1", "J3"}));
    clock.set(7);
    s.tick();
    assert(s.status("J3") == JobStatus::COMPLETED);

    s.submit("J4", 0, 0, {"J5"});
    try {
        s.submit("J5", 0, 0, {"J4"});
        assert(false);
    } catch (const SchedulerError& e) {
        std::cout << "REJECTED: " << e.what() << "\n";
    }
}

void cascadingCancel() {
    std::cout << "\n=== Cascading cancel ===\n";
    FakeClock clock;
    Scheduler s(clock);
    s.submit("A", 1, 0, {}, outcomes({false, false}), nullptr, std::make_shared<FixedBackoff>(1, 1));
    s.submit("B", 0, 0, {"A"});
    s.submit("C", 0, 0, {"B"});
    clock.set(1); s.tick();
    clock.set(2); s.tick();
    assert(s.status("B") == JobStatus::CANCELLED && s.status("C") == JobStatus::CANCELLED);

    s.submit("X", 10);
    s.submit("Y", 10, 0, {"X"});
    assert((s.cancel("X") == std::vector<std::string>{"X", "Y"}));
}

void recurringAndWorkerLimit() {
    std::cout << "\n=== Recurring + max 2 jobs per tick ===\n";
    FakeClock clock;
    Scheduler s(clock, /*maxJobsPerTick=*/2);
    s.submit("HEARTBEAT", 0, 5, {}, nullptr, std::make_shared<Recurring>(30));
    s.submit("LOW1", 0);
    s.submit("LOW2", 0);
    assert((ids(s.tick()) == std::vector<std::string>{"HEARTBEAT", "LOW1"}));
    clock.set(1);
    assert((ids(s.tick()) == std::vector<std::string>{"LOW2"}));
    for (long t : {30, 60}) {
        clock.set(t);
        s.tick();
    }
    assert((starts(s.getHistory("HEARTBEAT")) == std::vector<long>{0, 30, 60}));
}

void exponentialBackoff() {
    std::cout << "\n=== Exponential backoff ===\n";
    FakeClock clock;
    Scheduler s(clock);
    s.submit("FLAKY", 0, 0, {}, outcomes({false, false, false}), nullptr,
             std::make_shared<ExponentialBackoff>(3, 2));
    for (long t = 0; t < 20; t++) {
        clock.set(t);
        s.tick();
    }
    assert((starts(s.getHistory("FLAKY")) == std::vector<long>{0, 2, 6, 14}));
}

int main() {
    problemExample();
    cascadingCancel();
    recurringAndWorkerLimit();
    exponentialBackoff();
    std::cout << "\nAll scenarios passed.\n";
}
