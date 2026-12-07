#pragma once

#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>

class DependencyGraph {
    std::unordered_map<std::string, std::vector<std::string>> deps;              // job -> jobs it needs
    std::unordered_map<std::string, std::unordered_set<std::string>> children;   // job -> jobs that need it
    std::unordered_map<std::string, int> unmet;                                  // job -> deps not yet completed

public:
    // Adding jobId -> deps makes a cycle iff jobId is reachable from a dep.
    bool hasCycle(const std::string& jobId, const std::vector<std::string>& newDeps) const {
        std::vector<std::string> stack(newDeps.begin(), newDeps.end());
        std::unordered_set<std::string> seen;
        while (!stack.empty()) {
            std::string node = stack.back();
            stack.pop_back();
            if (node == jobId) return true;
            if (!seen.insert(node).second) continue;
            auto it = deps.find(node);
            if (it != deps.end()) stack.insert(stack.end(), it->second.begin(), it->second.end());
        }
        return false;
    }

    void add(const std::string& jobId, const std::vector<std::string>& jobDeps, int unmetCount) {
        deps[jobId] = jobDeps;
        for (const auto& d : jobDeps) children[d].insert(jobId);
        unmet[jobId] = unmetCount;
    }

    const std::unordered_set<std::string>& dependentsOf(const std::string& jobId) {
        return children[jobId];
    }

    // Returns dependents whose last unmet dependency was jobId.
    std::vector<std::string> onCompleted(const std::string& jobId) {
        std::vector<std::string> ready;
        for (const auto& child : children[jobId])
            if (--unmet[child] == 0) ready.push_back(child);
        return ready;
    }
};
