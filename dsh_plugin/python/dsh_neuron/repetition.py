"""Repetition detection over summarised reasoning rounds.

The detector combines text similarity with information-change signals
(new facts / evidence / constraints, changed conclusions, explicit
verification).  Text similarity alone can never mark a round as invalid
repetition: a cross-check may be worded almost identically yet still be a
legitimate verification step.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable, Optional


class RepetitionClass(str, Enum):
    NEW_INFORMATION = "new_information"
    EFFECTIVE_RECHECK = "effective_recheck"
    NECESSARY_ITERATION = "necessary_iteration"
    INVALID_REPETITION = "invalid_repetition"
    INCONCLUSIVE = "inconclusive"


@dataclass
class ReasoningRound:
    text: str
    summary: str = ""
    new_facts: list[str] = field(default_factory=list)
    new_evidence: list[str] = field(default_factory=list)
    new_constraints: list[str] = field(default_factory=list)
    conclusion: str = ""
    conclusion_changed: bool = False
    purpose: str = "explore"  # explore | recheck | cross_validate | revise
    verification_added: bool = False
    round_index: Optional[int] = None


@dataclass
class RepetitionVerdict:
    round_index: int
    similarity_to_previous: float
    max_similarity: float
    classification: RepetitionClass
    has_new_information: bool
    effective_progress: bool
    consecutive_no_progress: int
    summary: str
    reason: str


_CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]")
_WORD_RE = re.compile(r"[a-zA-Z0-9_]+")
_SENTENCE_RE = re.compile(r"(?<=[。！？!?.;；\n])")


def _normalise(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def summarize_round(text: str, max_chars: int = 240) -> str:
    """Build a deterministic extractive summary of one reasoning round."""
    cleaned = _normalise(text)
    if len(cleaned) <= max_chars:
        return cleaned
    sentences = [part.strip() for part in _SENTENCE_RE.split(cleaned) if part.strip()]
    if not sentences:
        return cleaned[: max(0, max_chars - 1)] + "…"
    chosen: list[str] = []
    used = 0
    for sentence in sentences:
        if used + len(sentence) > max_chars:
            break
        chosen.append(sentence)
        used += len(sentence)
    if chosen:
        return " ".join(chosen)[:max_chars]
    return cleaned[: max(0, max_chars - 1)] + "…"


def _tokens(text: str) -> set[str]:
    lowered = (text or "").lower()
    tokens = set(_WORD_RE.findall(lowered))
    # Order-insensitive CJK character set: a reworded Chinese sentence keeps
    # the same characters even when word order changes.
    tokens.update(_CJK_RE.findall(lowered))
    return tokens


def text_similarity(left: str, right: str) -> float:
    """Jaccard similarity over word tokens and CJK character bigrams."""
    left_tokens = _tokens(left)
    right_tokens = _tokens(right)
    if not left_tokens or not right_tokens:
        return 0.0
    union = left_tokens | right_tokens
    if not union:
        return 0.0
    return len(left_tokens & right_tokens) / len(union)


class RepetitionDetector:
    def __init__(
        self,
        similarity_threshold: float = 0.85,
        no_progress_threshold: int = 2,
        summary_max_chars: int = 240,
        history_limit: int = 50,
    ) -> None:
        self.similarity_threshold = float(similarity_threshold)
        self.no_progress_threshold = int(no_progress_threshold)
        self.summary_max_chars = int(summary_max_chars)
        self.history_limit = int(history_limit)
        self._history: list[ReasoningRound] = []
        self._summaries: list[str] = []
        self._consecutive_invalid = 0
        self._round_counter = 0

    @property
    def history(self) -> list[ReasoningRound]:
        return list(self._history)

    @property
    def consecutive_invalid_repetitions(self) -> int:
        return self._consecutive_invalid

    def reset(self) -> None:
        self._history.clear()
        self._summaries.clear()
        self._consecutive_invalid = 0
        self._round_counter = 0

    def observe(self, text: str, **signals: object) -> RepetitionVerdict:
        """Convenience wrapper accepting raw text plus ReasoningRound fields."""
        allowed = {
            key: value
            for key, value in signals.items()
            if key in ReasoningRound.__dataclass_fields__
        }
        for key in ("new_facts", "new_evidence", "new_constraints"):
            if key in allowed and isinstance(allowed[key], Iterable) and not isinstance(allowed[key], str):
                allowed[key] = list(allowed[key])  # type: ignore[arg-type]
        return self.observe_round(ReasoningRound(text=text, **allowed))  # type: ignore[arg-type]

    def observe_round(self, round_data: ReasoningRound) -> RepetitionVerdict:
        summary = round_data.summary or summarize_round(round_data.text, self.summary_max_chars)
        text_for_similarity = _normalise(round_data.text) + " " + _normalise(round_data.conclusion)

        previous_similarity = 0.0
        max_similarity = 0.0
        if self._history:
            previous_similarity = text_similarity(
                text_for_similarity,
                _normalise(self._history[-1].text) + " " + _normalise(self._history[-1].conclusion),
            )
            max_similarity = max(
                text_similarity(
                    text_for_similarity,
                    _normalise(previous.text) + " " + _normalise(previous.conclusion),
                )
                for previous in self._history
            )
            max_similarity = max(max_similarity, previous_similarity)

        new_facts = [item for item in round_data.new_facts if item]
        new_evidence = [item for item in round_data.new_evidence if item]
        new_constraints = [item for item in round_data.new_constraints if item]
        has_new_information = bool(new_facts or new_evidence or new_constraints)

        if round_data.conclusion_changed:
            classification = RepetitionClass.NECESSARY_ITERATION
            effective_progress = True
            reason = "结论被新证据/新约束修正（必要迭代）"
        elif has_new_information:
            if round_data.purpose in {"recheck", "cross_validate"} and round_data.verification_added:
                classification = RepetitionClass.EFFECTIVE_RECHECK
            else:
                classification = RepetitionClass.NEW_INFORMATION
            effective_progress = True
            reason = "出现新事实/证据/约束（有效进展）"
        elif round_data.purpose in {"recheck", "cross_validate"} and round_data.verification_added:
            classification = RepetitionClass.EFFECTIVE_RECHECK
            effective_progress = False
            reason = "对关键结论的复核/交叉验证（有效重复，不是无效循环）"
        elif max_similarity >= self.similarity_threshold:
            classification = RepetitionClass.INVALID_REPETITION
            effective_progress = False
            reason = "文本高度相似且未产生新事实/证据/约束（无效重复）"
        else:
            classification = RepetitionClass.INCONCLUSIVE
            effective_progress = False
            reason = "未检测到新信息，但文本差异较大，不能仅凭相似度判定为重复"

        if classification is RepetitionClass.INVALID_REPETITION:
            self._consecutive_invalid += 1
        else:
            # New progress, necessary iteration, valid recheck and inconclusive
            # rounds all reset the invalid-repetition streak: similarity alone is
            # never sufficient to stop work.
            self._consecutive_invalid = 0

        self._round_counter += 1
        stored = ReasoningRound(
            text=round_data.text,
            summary=summary,
            new_facts=list(new_facts),
            new_evidence=list(new_evidence),
            new_constraints=list(new_constraints),
            conclusion=round_data.conclusion,
            conclusion_changed=round_data.conclusion_changed,
            purpose=round_data.purpose,
            verification_added=round_data.verification_added,
            round_index=round_data.round_index if round_data.round_index is not None else self._round_counter,
        )
        self._history.append(stored)
        self._summaries.append(summary)
        if len(self._history) > self.history_limit:
            self._history.pop(0)
            self._summaries.pop(0)

        return RepetitionVerdict(
            round_index=stored.round_index or self._round_counter,
            similarity_to_previous=previous_similarity,
            max_similarity=max_similarity,
            classification=classification,
            has_new_information=has_new_information,
            effective_progress=effective_progress,
            consecutive_no_progress=self._consecutive_invalid,
            summary=summary,
            reason=reason,
        )
