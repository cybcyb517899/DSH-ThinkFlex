"""DSH-ThinkFlex Cognitive Governor — Phase 1 standalone core."""
from __future__ import annotations

from .budget import BudgetManager, BudgetPolicy, DEFAULT_POLICIES
from .autonomy import (
    ApprovalDecision,
    AutonomyBudget,
    AutonomyEngine,
    AutonomyError,
    ExperimentRegistry,
    ExperimentSpec,
    GapContext,
    KnowledgeGap,
    KnowledgeGapDetector,
    ResearchPlan,
    ResearchPlanner,
    SelfEvaluation,
    SelfEvaluator,
)
from .complexity import ComplexityEstimate, ComplexityEstimator, ComplexityMetrics
from .confidence import ConfidenceAssessment, ConfidenceEvaluator, EvidenceItem
from .config import DEFAULT_CONFIG, load_config
from .evaluation import AnswerQualityEvaluator, MetricsCollector, ProgressEvaluator, RunMetrics
from .governor import AuditLog, Governor, GovernorSession
from .memory import (
    MemoryEngine,
    MemoryRecord,
    MemoryService,
    NullMemoryEngine,
    SQLiteMemoryEngine,
)
from .neural import (
    Event,
    LIFConfig,
    LIFNeuron,
    NeuralScheduler,
    SchedulerConfig,
    SimulationResult,
)
from .models import (
    Action,
    BudgetLevel,
    CognitionState,
    GovernorDecision,
    ReasoningBudget,
    ReasoningMode,
    StopReason,
    TaskContext,
    TaskType,
    VerificationStatus,
)
from .repetition import RepetitionClass, RepetitionDetector, ReasoningRound, RepetitionVerdict
from .stop_controller import StopContext, StopController, StopDecision
from .task_classifier import ClassificationResult, TaskClassifier

__version__ = "0.1.0"

__all__ = [
    "__version__",
    "Governor",
    "GovernorSession",
    "AuditLog",
    "TaskClassifier",
    "ClassificationResult",
    "ComplexityEstimator",
    "ComplexityMetrics",
    "ComplexityEstimate",
    "BudgetManager",
    "BudgetPolicy",
    "DEFAULT_POLICIES",
    "RepetitionDetector",
    "RepetitionClass",
    "RepetitionVerdict",
    "ReasoningRound",
    "ConfidenceEvaluator",
    "ConfidenceAssessment",
    "EvidenceItem",
    "StopController",
    "StopContext",
    "StopDecision",
    "TaskContext",
    "ReasoningBudget",
    "CognitionState",
    "GovernorDecision",
    "TaskType",
    "ReasoningMode",
    "BudgetLevel",
    "Action",
    "StopReason",
    "VerificationStatus",
    "AnswerQualityEvaluator",
    "ProgressEvaluator",
    "MetricsCollector",
    "RunMetrics",
    "load_config",
    "DEFAULT_CONFIG",
    "MemoryEngine",
    "MemoryRecord",
    "MemoryService",
    "NullMemoryEngine",
    "SQLiteMemoryEngine",
    "LIFConfig",
    "LIFNeuron",
    "Event",
    "SchedulerConfig",
    "SimulationResult",
    "NeuralScheduler",
    "AutonomyBudget",
    "AutonomyEngine",
    "AutonomyError",
    "ApprovalDecision",
    "ExperimentRegistry",
    "ExperimentSpec",
    "GapContext",
    "KnowledgeGap",
    "KnowledgeGapDetector",
    "ResearchPlan",
    "ResearchPlanner",
    "SelfEvaluation",
    "SelfEvaluator",
]
