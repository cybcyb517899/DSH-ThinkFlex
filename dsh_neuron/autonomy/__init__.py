"""Phase 6 autonomous cognition: gap discovery, plans, approval, evaluation."""
from __future__ import annotations

from .builtin import EXPERIMENT_NAME, default_registry, phase5_neural_probe
from .discovery import KnowledgeGapDetector, stable_id
from .evaluator import SelfEvaluator
from .executor import ApprovedExperimentExecutor, ExperimentRegistry
from .models import (
    ApprovalDecision,
    ApprovalRequired,
    AutonomyBudget,
    AutonomyError,
    BudgetExceeded,
    ExperimentResult,
    ExperimentSpec,
    GapContext,
    KnowledgeGap,
    ResearchPlan,
    SelfEvaluation,
    UnknownExperiment,
    UnsafeExperiment,
)
from .planner import ResearchPlanner
from .service import AutonomyEngine

__all__ = [
    "AutonomyBudget",
    "AutonomyEngine",
    "EXPERIMENT_NAME",
    "default_registry",
    "phase5_neural_probe",
    "AutonomyError",
    "ApprovalDecision",
    "ApprovalRequired",
    "BudgetExceeded",
    "ExperimentRegistry",
    "ExperimentResult",
    "ExperimentSpec",
    "GapContext",
    "KnowledgeGap",
    "KnowledgeGapDetector",
    "ResearchPlan",
    "ResearchPlanner",
    "SelfEvaluation",
    "SelfEvaluator",
    "UnknownExperiment",
    "UnsafeExperiment",
    "ApprovedExperimentExecutor",
    "stable_id",
]
