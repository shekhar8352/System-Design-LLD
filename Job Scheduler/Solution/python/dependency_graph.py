from collections import defaultdict


class DependencyGraph:
    def __init__(self):
        self.deps = {}                        # job -> jobs it needs
        self.dependents = defaultdict(set)    # job -> jobs that need it
        self.unmet = {}                       # job -> count of deps not yet completed

    def has_cycle(self, job_id, deps):
        # Adding job_id -> deps makes a cycle iff job_id is reachable from a dep.
        stack, seen = list(deps), set()
        while stack:
            node = stack.pop()
            if node == job_id:
                return True
            if node not in seen:
                seen.add(node)
                stack.extend(self.deps.get(node, []))
        return False

    def add(self, job_id, deps, unmet):
        self.deps[job_id] = list(deps)
        for d in deps:
            self.dependents[d].add(job_id)
        self.unmet[job_id] = unmet

    def on_completed(self, job_id):
        """Returns dependents whose last unmet dependency was job_id."""
        ready = []
        for child in self.dependents[job_id]:
            self.unmet[child] -= 1
            if self.unmet[child] == 0:
                ready.append(child)
        return ready
