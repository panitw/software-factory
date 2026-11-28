from abc import ABC, abstractmethod


class AgentAdapter(ABC):
    @abstractmethod
    def execute(self, plan, workspace, run_dir):
        """Return a validated-shape proposal; never execute returned shell commands."""
