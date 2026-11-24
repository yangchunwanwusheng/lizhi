"""反事实代码变异追问与证据锚定 Critic-Verifier 双审引擎（ProofPilot 2.0 突破一核心机制）。"""

from proofpilot.domain.counterfactual.mutator import (
    CounterfactualProbe,
    generate_counterfactual_probes,
)
from proofpilot.domain.counterfactual.verifier import (
    VerificationReport,
    verify_assessment_with_evidence,
)

__all__ = [
    "CounterfactualProbe",
    "VerificationReport",
    "generate_counterfactual_probes",
    "verify_assessment_with_evidence",
]
