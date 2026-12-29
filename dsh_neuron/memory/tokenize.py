"""Chinese-aware tokenization and concept expansion for Memory v2.

Memory search must keep working when the user paraphrases a past task in
Chinese.  Splitting on whitespace cannot segment CJK text, so this module
provides a deterministic, dependency-free pipeline:

* a small built-in concept lexicon (technical support vocabulary) with
  synonyms, matched by longest-match segmentation on CJK runs;
* CJK character bigrams as a fallback for words outside the lexicon;
* Latin word splitting (camelCase / snake_case / version numbers);
* stopword and function-character filtering;
* ``concepts_in()`` for concept-level matching, which is what lets
  "被扣了两次钱" meet "重复扣款" without an embedding model.

Nothing here claims semantic understanding; it is lexical matching plus a
curated synonym table, so behaviour stays reproducible and testable.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

CJK_CLASS = r"\u3400-\u4dbf\u4e00-\u9fff"
CJK_RUN = re.compile(rf"[{CJK_CLASS}]+")
_TERM_RE = re.compile(
    rf"[0-9]+(?:\.[0-9]+)+|[A-Za-z_][A-Za-z0-9_]*|[0-9]+|[{CJK_CLASS}]+"
)

#: Recall threshold: below this a record is not returned by ``search()``.
DEFAULT_RECALL_THRESHOLD = 0.45
#: Injection threshold: below this a record is not auto-injected into a prompt.
DEFAULT_INJECT_THRESHOLD = 0.65

#: Concept -> synonyms.  Keys are concept ids (Chinese labels); values are the
#: surface forms found in user text (Chinese and English).  Keep this list
#: short and domain-oriented: it is a synonym table, not a general dictionary.
CONCEPT_ALIASES: dict[str, tuple[str, ...]] = {
    "扣款": (
        "扣款",
        "扣钱",
        "扣费",
        "被扣",
        "重复扣款",
        "重复扣",
        "多扣",
        "扣了",
        "double charge",
        "charged twice",
        "charge twice",
        "duplicate charge",
    ),
    "重复": ("重复", "两次", "多次", "反复", "duplicate", "repeated", "again and again"),
    "回调": ("回调", "回传", "callback", "webhook"),
    "幂等": ("幂等", "幂等键", "幂等性", "idempotent", "idempotency"),
    "支付": ("支付", "付款", "payment"),
    "订单": ("订单", "order"),
    "超时": ("超时", "卡住", "timeout", "timed out", "timing out", "time out", "hanging", "hangs"),
    "会话": ("会话", "session"),
    "死锁": ("死锁", "deadlock"),
    "并发": ("并发", "竞态", "concurrency", "race condition"),
    "加锁": ("加锁", "锁顺序", "锁范围", "lock order"),
    "缓存": ("缓存", "cache"),
    "数据库": ("数据库", "database", "sqlite", "mysql", "postgres"),
    "接口": ("接口", "api", "endpoint"),
    "参数": ("参数", "入参", "param", "parameter", "argument"),
    "配置": ("配置", "设置", "config", "configuration", "settings"),
    "日志": ("日志", "log", "logs"),
    "内存": ("内存", "memory", "oom", "泄漏", "泄露", "leak"),
    # 通用技术概念组（2026-12-29 补）：口语说法与记录里的术语互通，
    # 如问句说“垃圾回收/翻页/散列/限流”、记录写 GC/分页/加盐/令牌桶。
    "垃圾回收": (
        "垃圾回收",
        "内存回收",
        "gc",
        "full gc",
        "garbage collection",
    ),
    "分页": ("分页", "翻页", "游标分页", "offset分页", "pagination"),
    "密码哈希": (
        "密码哈希",
        "散列",
        "哈希",
        "加盐",
        "bcrypt",
        "md5",
        "彩虹表",
    ),
    "限流": ("限流", "令牌桶", "rate limit", "rate limiting", "throttling"),
    "版本": ("版本", "version", "release"),
    "部署": ("部署", "上线", "发布", "deploy", "deployment"),
    "编译": ("编译", "构建", "compile", "build"),
    "测试": ("测试", "test", "tests", "unittest"),
    "插件": ("插件", "plugin", "extension"),
    "提示词": ("提示词", "prompt"),
    "积分": ("积分", "不定积分", "求积分", "integral", "antiderivative", "∫"),
    "分部积分": ("分部积分", "integration by parts", "by parts"),
    "极值": ("极值", "极大值", "极小值", "驻点", "导数", "derivative"),
    "授权": ("授权", "权限", "permission", "authorization", "authorisation"),
    "网络": ("网络", "连接", "network", "connection", "connect"),
    "文件": ("文件", "目录", "文件夹", "file", "directory", "folder"),
    "错误": ("错误", "报错", "异常", "失败", "error", "exception", "failure", "bug"),
    "修复": ("修复", "解决", "fix", "fixed", "resolve", "solution"),
    "根因": ("根因", "根本原因", "root cause", "cause"),
}

_CJK_STOPWORDS = frozenset(
    {
        "的",
        "了",
        "着",
        "过",
        "地",
        "得",
        "是",
        "不是",
        "是不是",
        "在",
        "有",
        "没有",
        "和",
        "与",
        "及",
        "或",
        "或者",
        "但",
        "但是",
        "不过",
        "而",
        "而且",
        "因为",
        "所以",
        "如果",
        "那么",
        "然后",
        "接着",
        "以及",
        "关于",
        "对于",
        "通过",
        "根据",
        "按照",
        "比如",
        "例如",
        "什么",
        "怎么",
        "怎样",
        "如何",
        "为什么",
        "哪里",
        "哪个",
        "哪些",
        "多少",
        "几",
        "一下",
        "一次",
        "一些",
        "这个",
        "那个",
        "这些",
        "那些",
        "这样",
        "那样",
        "我们",
        "你们",
        "他们",
        "她们",
        "它们",
        "自己",
        "大家",
        "现在",
        "目前",
        "今天",
        "明天",
        "昨天",
        "时候",
        "已经",
        "正在",
        "还是",
        "可以",
        "能够",
        "需要",
        "应该",
        "可能",
        "必须",
        "一定",
        "问题",
        "情况",
        "那边",
        "这边",
        "里面",
        "外面",
        "上面",
        "下面",
        "之后",
        "之前",
        "以后",
        "以前",
        "的话",
        "一下",
        "是不是",
    }
)

#: Characters that rarely carry retrieval signal on their own.  A bigram made
#: only of these characters is dropped.
_FUNCTION_CHARS = frozenset(
    "的了着过地得是在有和与及或但而并且因为所以如果那么然后接着以及关于对于通过根据按照"
    "比如例如什么怎么怎样如何为什么哪里哪个哪些多少几一下个些这那这样那样我们你们他们她们它们"
    "自己大家现在目前今天明天昨天时候已经正在还是可以能够需要应该可能必须一定问题情况那边这边"
    "里面外面上面下面之后之前以后以前的话吗呢吧啊么呀哇哦哈嗯诶唉哎喂嘿喔咯喽啦嘛呗哦呀"
    "又出不很更最太也都还就要把被让给对向从到将已曾能可须应想要说看做为于其之以所然此彼每各"
    "另别只才刚正便却竟反倒岂难道呢嘛"
)

_LATIN_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "but",
        "if",
        "then",
        "than",
        "so",
        "to",
        "of",
        "in",
        "on",
        "at",
        "for",
        "with",
        "from",
        "by",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "has",
        "have",
        "had",
        "do",
        "does",
        "did",
        "will",
        "would",
        "can",
        "could",
        "should",
        "may",
        "might",
        "must",
        "not",
        "no",
        "it",
        "its",
        "this",
        "that",
        "these",
        "those",
        "there",
        "here",
        "when",
        "while",
        "about",
        "into",
        "over",
        "after",
        "before",
        "up",
        "down",
        "out",
        "off",
        "again",
        "just",
        "also",
        "too",
        "very",
        "really",
        "still",
        "even",
        "more",
        "most",
        "less",
        "least",
        "some",
        "any",
        "all",
        "each",
        "every",
        "other",
        "such",
        "only",
        "own",
        "same",
        "both",
        "few",
        "many",
        "much",
        "one",
        "two",
        "three",
        "keeps",
        "keep",
        "kept",
        "please",
        "help",
        "want",
        "wants",
        "need",
        "needs",
        "like",
        "get",
        "gets",
        "got",
    }
)


@dataclass(frozen=True)
class Term:
    """One query/record term with a weight and an optional concept id."""

    text: str
    weight: float
    concept: str = ""


def _alias_is_cjk(alias: str) -> bool:
    return CJK_RUN.search(alias) is not None


def _build_index() -> tuple[
    dict[str, str],
    list[tuple[str, str]],
    list[tuple[str, str]],
    list[tuple[re.Pattern[str], str]],
]:
    alias_to_concept: dict[str, str] = {}
    cjk_aliases: list[tuple[str, str]] = []
    latin_aliases: list[tuple[str, str]] = []
    latin_patterns: list[tuple[re.Pattern[str], str]] = []
    for concept, aliases in CONCEPT_ALIASES.items():
        for alias in aliases:
            key = alias.strip().lower()
            if not key:
                continue
            alias_to_concept.setdefault(key, concept)
            if _alias_is_cjk(key):
                cjk_aliases.append((key, concept))
            else:
                latin_aliases.append((key, concept))
                latin_patterns.append(
                    (
                        re.compile(
                            rf"(?<![a-z0-9_]){re.escape(key)}(?![a-z0-9_])"
                        ),
                        concept,
                    )
                )
    cjk_aliases.sort(key=lambda item: len(item[0]), reverse=True)
    return alias_to_concept, cjk_aliases, latin_aliases, latin_patterns


(
    _ALIAS_TO_CONCEPT,
    _CJK_ALIASES,
    _LATIN_ALIASES,
    _LATIN_PATTERNS,
) = _build_index()

_CJK_LEXICON: dict[str, str] = {}
for _alias, _concept in _CJK_ALIASES:
    _CJK_LEXICON.setdefault(_alias, _concept)
_MAX_CJK_ALIAS = max((len(alias) for alias in _CJK_LEXICON), default=1)


def _split_latin(piece: str) -> list[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", piece)
    return [part for part in spaced.lower().split("_") if part]


def _segment_cjk(piece: str) -> Iterable[Term]:
    index = 0
    length = len(piece)
    while index < length:
        matched = ""
        for size in range(min(_MAX_CJK_ALIAS, length - index), 1, -1):
            candidate = piece[index : index + size]
            if candidate in _CJK_LEXICON:
                matched = candidate
                break
        if matched:
            if matched not in _CJK_STOPWORDS:
                yield Term(matched, 2.0, _CJK_LEXICON[matched])
            index += len(matched)
            continue
        if index + 1 < length:
            bigram = piece[index : index + 2]
            if bigram not in _CJK_STOPWORDS and not all(
                char in _FUNCTION_CHARS for char in bigram
            ):
                yield Term(bigram, 0.5)
            index += 1
        else:
            char = piece[index]
            if char not in _FUNCTION_CHARS and char not in _CJK_STOPWORDS:
                yield Term(char, 0.5)
            index += 1


def terms(text: str) -> list[Term]:
    """Tokenize ``text`` into weighted terms, preserving first-seen order."""
    if not text:
        return []
    lowered = text.lower()
    found: dict[str, Term] = {}

    def add(term: Term) -> None:
        if not term.text:
            return
        current = found.get(term.text)
        if current is None or term.weight > current.weight:
            found[term.text] = term

    # Latin phrases such as "timing out" are matched on word boundaries.
    for alias, concept in _LATIN_ALIASES:
        if re.search(rf"(?<![a-z0-9_]){re.escape(alias)}(?![a-z0-9_])", lowered):
            add(Term(alias, 2.0, concept))

    for match in _TERM_RE.finditer(text):
        piece = match.group(0)
        if CJK_RUN.fullmatch(piece):
            for term in _segment_cjk(piece):
                add(term)
            continue
        for word in _split_latin(piece):
            if word in _LATIN_STOPWORDS:
                continue
            if len(word) < 2 and not word.isdigit():
                continue
            concept = _ALIAS_TO_CONCEPT.get(word, "")
            add(Term(word, 2.0 if concept else 1.0, concept))
    return list(found.values())


def concepts_in(text: str) -> frozenset[str]:
    """Return the set of lexicon concepts mentioned in ``text``."""
    if not text:
        return frozenset()
    lowered = text.lower()
    found: set[str] = set()
    for alias, concept in _CJK_ALIASES:
        if alias in lowered:
            found.add(concept)
    for pattern, concept in _LATIN_PATTERNS:
        if pattern.search(lowered):
            found.add(concept)
    return frozenset(found)


def tokenize(text: str) -> list[str]:
    """Convenience helper: term surface forms only (for tests and debugging)."""
    return [term.text for term in terms(text)]


__all__ = [
    "CONCEPT_ALIASES",
    "DEFAULT_INJECT_THRESHOLD",
    "DEFAULT_RECALL_THRESHOLD",
    "Term",
    "concepts_in",
    "terms",
    "tokenize",
]
