from factory.adapters.base import AgentAdapter
from factory.common import Blocked


class ManualAdapter(AgentAdapter):
    def execute(self, plan, workspace, run_dir):
        raise Blocked("Awaiting manual implementation in this run's workspace; then use verify --run RUN-ID")
