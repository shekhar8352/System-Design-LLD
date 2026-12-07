#pragma once
/*
 * Two heaps:
 *   timerHeap : PENDING jobs ordered by executeAt (not due yet)
 *   readyHeap : due jobs ordered by SchedulingPolicy
 * Jobs waiting on deps are in neither; they join timerHeap once unblocked.
 * Stale heap entries (cancelled / re-queued jobs) are skipped via job.version.
 *
 * Decisions:
 *   - A dependency may be a job not submitted yet (the dependent just waits).
 *   - A dependency counts as satisfied after its first successful run.
 *   - Permanent failure or cancel of a job cancels all its pending dependents.
 */

#include <deque>
#include <functional>
#include <iostream>
#include <queue>
#include <unordered_map>
#include <unordered_set>

#include "clock.h"
#include "dependency_graph.h"
#include "models.h"
#include "scheduling_policy.h"

class Scheduler {
    using TimerEntry = std::tuple<long, long, std::string, int>;   // executeAt, seq, id, version
    using ReadyEntry = std::tuple<Key, std::string, int>;          // key, id, version
    template <class T> using MinHeap = std::priority_queue<T, std::vector<T>, std::greater<T>>;

    const Clock& clock;
    std::shared_ptr<SchedulingPolicy> policy;
    int maxJobsPerTick;  // 0 = unlimited
    std::unordered_map<std::string, Job> jobs;
    DependencyGraph graph;
    MinHeap<TimerEntry> timerHeap;
    MinHeap<ReadyEntry> readyHeap;
    std::vector<ExecutionRecord> history;
    long nextSeq = 0;

public:
    explicit Scheduler(const Clock& clock, int maxJobsPerTick = 0,
                       std::shared_ptr<SchedulingPolicy> policy = std::make_shared<PriorityPolicy>())
        : clock(clock), policy(std::move(policy)), maxJobsPerTick(maxJobsPerTick) {}

    // ---------- public API ----------

    void submit(const std::string& id, long executeAt, int priority = 0,
                const std::vector<std::string>& deps = {}, Work work = nullptr,
                std::shared_ptr<Schedule> schedule = nullptr,
                std::shared_ptr<RetryPolicy> retryPolicy = nullptr) {
        if (jobs.count(id)) throw SchedulerError("duplicate job " + id);
        if (graph.hasCycle(id, deps)) throw SchedulerError("cycle detected submitting " + id);
        int unmet = 0;
        for (const auto& d : deps) {
            auto it = jobs.find(d);
            if (it != jobs.end() && (it->second.status == JobStatus::CANCELLED ||
                                     it->second.status == JobStatus::FAILED))
                throw SchedulerError(id + " depends on dead job " + d);
            if (it == jobs.end() || !it->second.completedOnce) unmet++;
        }

        Job job{id, executeAt, priority, deps,
                work ? work : [] { return true; },
                schedule ? schedule : std::make_shared<OneTime>(),
                retryPolicy ? retryPolicy : std::make_shared<FixedBackoff>(),
                nextSeq++};
        graph.add(id, deps, unmet);
        Job& j = jobs.emplace(id, std::move(job)).first->second;
        if (unmet == 0) {
            j.moveTo(JobStatus::PENDING);
            pushTimer(j);
        }
        std::cout << "submit " << id << " -> " << toString(j.status) << "\n";
    }

    std::vector<std::string> cancel(const std::string& id) {
        Job& job = get(id);
        if (job.status != JobStatus::PENDING && job.status != JobStatus::WAITING_ON_DEPS)
            throw SchedulerError("cannot cancel " + id + ": " + toString(job.status));
        return cascadeCancel(id, true);
    }

    std::vector<ExecutionRecord> tick() { return runDueJobs(clock.now()); }

    std::vector<ExecutionRecord> runDueJobs(long now) {
        std::vector<ExecutionRecord> ran;
        promoteDue(now);
        while (!readyHeap.empty()) {
            if (maxJobsPerTick && (int)ran.size() == maxJobsPerTick) break;
            auto [key, id, version] = readyHeap.top();
            readyHeap.pop();
            Job& job = jobs.at(id);
            if (job.version != version || job.status != JobStatus::PENDING) continue;
            ran.push_back(run(job, now));
            promoteDue(now);  // jobs unblocked this tick may run now
        }
        return ran;
    }

    JobStatus status(const std::string& id) { return get(id).status; }

    std::vector<ExecutionRecord> getHistory(const std::string& id = "") const {
        std::vector<ExecutionRecord> out;
        for (const auto& r : history)
            if (id.empty() || r.jobId == id) out.push_back(r);
        return out;
    }

private:
    // ---------- execution ----------

    ExecutionRecord run(Job& job, long now) {
        job.moveTo(JobStatus::RUNNING);
        job.attempts++;
        bool ok;
        try {
            ok = job.work();
        } catch (...) {
            ok = false;
        }
        ExecutionRecord rec{job.id, job.attempts, now, now, ok ? JobOutcome::SUCCESS : JobOutcome::FAILURE};
        history.push_back(rec);
        std::cout << "  t=" << now << " run " << rec.str() << "\n";
        ok ? onSuccess(job, now) : onFailure(job, now);
        return rec;
    }

    void onSuccess(Job& job, long now) {
        job.moveTo(JobStatus::COMPLETED);
        bool firstTime = !job.completedOnce;
        job.completedOnce = true;

        if (auto next = job.schedule->nextRun(now)) {  // recurring
            job.moveTo(JobStatus::PENDING);
            job.executeAt = *next;
            job.attempts = 0;
            pushTimer(job);
        }

        if (firstTime) {
            for (const auto& childId : graph.onCompleted(job.id)) {
                auto it = jobs.find(childId);
                if (it != jobs.end() && it->second.status == JobStatus::WAITING_ON_DEPS) {
                    it->second.moveTo(JobStatus::PENDING);
                    pushTimer(it->second);
                }
            }
        }
    }

    void onFailure(Job& job, long now) {
        job.moveTo(JobStatus::FAILED);
        if (job.retryPolicy->canRetry(job.attempts)) {
            job.moveTo(JobStatus::PENDING);
            job.executeAt = now + job.retryPolicy->delay(job.attempts);
            pushTimer(job);
            std::cout << "    " << job.id << " retry at t=" << job.executeAt << "\n";
        } else {
            std::cout << "    " << job.id << " failed permanently\n";
            cascadeCancel(job.id, false);
        }
    }

    std::vector<std::string> cascadeCancel(const std::string& root, bool includeSelf) {
        std::vector<std::string> cancelled;
        std::deque<std::string> q{root};
        std::unordered_set<std::string> seen{root};
        while (!q.empty()) {
            std::string curId = q.front();
            q.pop_front();
            auto it = jobs.find(curId);
            if (it == jobs.end()) continue;
            Job& cur = it->second;
            if (curId != root || includeSelf) {
                if (cur.status != JobStatus::PENDING && cur.status != JobStatus::WAITING_ON_DEPS)
                    continue;  // already finished
                cur.moveTo(JobStatus::CANCELLED);
                cancelled.push_back(curId);
            }
            for (const auto& child : graph.dependentsOf(curId))
                if (seen.insert(child).second) q.push_back(child);
        }
        if (!cancelled.empty()) {
            std::cout << "    cancelled";
            for (const auto& c : cancelled) std::cout << " " << c;
            std::cout << "\n";
        }
        return cancelled;
    }

    // ---------- heaps ----------

    void pushTimer(Job& job) {
        job.version++;
        timerHeap.push({job.executeAt, job.seq, job.id, job.version});
    }

    void promoteDue(long now) {
        while (!timerHeap.empty() && std::get<0>(timerHeap.top()) <= now) {
            auto [at, seq, id, version] = timerHeap.top();
            timerHeap.pop();
            Job& job = jobs.at(id);
            if (job.version == version && job.status == JobStatus::PENDING)
                readyHeap.push({policy->key(job), id, version});
        }
    }

    Job& get(const std::string& id) {
        auto it = jobs.find(id);
        if (it == jobs.end()) throw SchedulerError("unknown job " + id);
        return it->second;
    }
};
