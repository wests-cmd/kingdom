class WorkloadBalancer:

    def __init__(self):
        self.knights = [
            "planner",
            "coder",
            "researcher",
            "security"
        ]

    def select_knight(self, task, enabled=None):

        task = str(task).lower()

        selected = "coder" if "code" in task else "security" if "security" in task else "researcher" if "research" in task else "planner"
        if enabled is not None:
            available = [role for role in self.knights if role in enabled]
            if not available:
                raise RuntimeError("No Knight is enabled by the active installation profile")
            # Keep routing inside the caller's already-authorized candidate set.
            # The prompt-derived role is a preference, not an authority grant.
            if selected not in available:
                return available[0]
        return selected
