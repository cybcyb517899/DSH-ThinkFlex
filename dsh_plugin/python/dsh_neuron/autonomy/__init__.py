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
from .reflection import (
    ReflectionConfig,
    ReflectionEntry,
    ReflectionItem,
    detect_triggers,
)
from .service import AutonomyEngine
from .store import AutonomyStore

__all__ = [
    "AutonomyBudget",
    "AutonomyEngine",
    "AutonomyStore",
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
    "ReflectionConfig",
    "ReflectionEntry",
    "ReflectionItem",
    "detect_triggers",
    "ResearchPlan",
    "ResearchPlanner",
    "SelfEvaluation",
    "SelfEvaluator",
    "UnknownExperiment",
    "UnsafeExperiment",
    "ApprovedExperimentExecutor",
    "stable_id",
]
