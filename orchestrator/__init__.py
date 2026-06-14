"""OrchestratedEvolutionaryReasoning — CLIサブエージェントによる複合推論オーケストレータ。"""

from .cli import CLIAdapter, MockAdapter, AgentResult
from .candidates import Candidate, IdGen
from .subprocesses import competitive, collaborative, Pipeline

__all__ = [
    "CLIAdapter",
    "MockAdapter",
    "AgentResult",
    "Candidate",
    "IdGen",
    "competitive",
    "collaborative",
    "Pipeline",
]
