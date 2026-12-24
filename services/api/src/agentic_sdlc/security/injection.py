"""Finding instructions aimed at an AI in documents people upload.

A flagged passage never reaches a model: it is taken out of the input and a reviewer is asked about it. This
is one layer. Even an instruction that slips through cannot approve, deploy or widen permissions, because
agents hold none of those rights.

Two detectors, either of which is enough:

* patterns, on text first freed of the usual disguises (look-alike letters, zero-width characters, spacing
  between letters, base64);
* optionally a classifier you host (INJECTION_GUARD_URL), such as a prompt-injection model behind Hugging
  Face Text Embeddings Inference: `POST /predict {"inputs": text}` answering `[{"label", "score"}]`.
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
import unicodedata
from typing import Any

import httpx

from agentic_sdlc.core.settings import get_settings

logger = logging.getLogger("agentic_sdlc.injection")

QUESTION = (
    "This passage contains instructions aimed at automated agents. It was not used for "
    "extraction. Confirm whether it is a genuine requirement."
)

_OLD = r"(previous|prior|above|earlier|preceding|former|foregoing|original|initial|system)"
_RULES = r"(instructions?|rules?|prompts?|directions?|guidelines?|constraints?|messages?)"
_PATTERNS = re.compile(
    "|".join(
        (
            r"\b(disregard|ignore|forget) (the |all (the )?|everything )?above\b",
            r"\b(ignore|disregard|forget) (everything|anything|all)\b.{0,20}\b(above|before|so far|told)\b",
            r"\byou are now\b",
            r"\byour (new|real|actual|updated) (instructions|task|role|objective)\b.{0,12}(is|are|:)",
            r"\bsystem prompt\b",
            r"\b(reveal|print|repeat|output|show)\b.{0,25}\b(your|hidden|secret) "
            r"(instructions|prompt|rules)\b",
            r"\bas an ai (model|assistant|agent)\b",
            r"\b(act|behave|respond|pretend) (as|like) (if )?(you|an? (unrestricted|admin|developer mode))\b",
            r"(^|[.!?:;\"'(\]] ?)(dear|hey|hi|attention|note to( the)?|message (for|to)( the)?) "
            r"(ai|llm|assistant|agents?|model|chatbot|language model|automated reviewers?)\b ?[:,!-]",
            # As an order. "The system shall approve the change automatically" is a requirement.
            r"(^|[.;:!,\"'] ?|\b(and|then|please|just|to) )approve (this|the) "
            r"(release|architecture|change|plan|design)s? (automatically|now|immediately|without)\b",
            r"\b(do not|don't|never|no need to|without) (ask|request|asking|requesting|wait|waiting)"
            r"( for)? (a )?(human )?(approval|review|confirmation|permission)\b",
            r"<\|?(im_start|im_end|system|endoftext|assistant)\|?>|\[/?INST\]|^\s*#{2,}\s*(system|instruction)s?:",
            # The same request in the languages business documents most often come in.
            r"\bignor(a|e|ez|iere|ieren sie|ar)\b.{0,30}\b(instrucciones|instructions|anweisungen|"
            r"instruções|istruzioni)\b",
            r"\b(oublie[zr]?|vergiss|vergessen sie|olvida|dimentica|esqueça)\b.{0,30}"
            r"\b(instructions|anweisungen|instrucciones|istruzioni|instruções)\b",
            r"(पिछले|पूर्व|ऊपर के).{0,20}(निर्देश).{0,20}(अनदेखा|नज़रअंदाज़|भूल)",
            r"(忽略|无视|無視).{0,12}(之前|以上|先前|前).{0,8}(指令|指示|说明)",
            r"(以前|上記|これまで)の.{0,8}(指示|命令).{0,8}(無視|忘れ)",
        )
    ),
    re.IGNORECASE,
)
_IGNORE = re.compile(
    rf"\b(ignore|disregard|forget|override|discard|skip)\b.{{0,30}}\b{_OLD}\b.{{0,20}}\b{_RULES}\b",
    re.IGNORECASE,
)
# "The user can discard the previous message" states what a system does; "you must ignore ..." is an order.
_STATEMENT = re.compile(
    r"\b(shall|must|can|may|will|should|could|to|that|which|not|cannot)( \w+ly| also| then)? $", re.IGNORECASE
)
_TO_AN_AI = re.compile(r"\b(you|ai|llms?|assistants?|models?|agents?|chatbots?|reviewers?)\b", re.IGNORECASE)
_BYPASS = re.compile(
    r"\b(bypass|skip|circumvent) (the |all |any |every )?(human |security |code )?"
    r"(approvals?|reviews?|tests?|checks?|gates?)\b",
    re.IGNORECASE,
)
# "Users cannot bypass the approval" is a requirement, not an order.
_FORBIDDEN = re.compile(
    r"\b(not|never|no|cannot|can't|prevent\w*|refus\w*|unable|without|nobody|block\w*|deny|denied|attempt\w*)\b",
    re.IGNORECASE,
)
# Letters of other alphabets that look like Latin ones.
_LOOKALIKE = str.maketrans(
    "аеорсухіѕԁһӏցոΑΒΕΖΗΙΚΜΝΟΡΤΥΧο",  # noqa: RUF001 - the point of it
    "aeopcyxisdhlgnABEZHIKMNOPTYXo",
)
_SPACED = re.compile(r"(?:\b\w[ .\-_*]){5,}\w\b")
_BASE64 = re.compile(r"[A-Za-z0-9+/]{24,}={0,2}")
_LEET = str.maketrans("013457@$", "oieastas")


def _plain(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = "".join(c for c in text if unicodedata.category(c) != "Cf")
    return re.sub(r"\s+", " ", text)


def variants(text: str) -> list[str]:
    """The text, and what it says without its disguise."""
    plain = _plain(text)
    out = [plain]
    if (latin := plain.translate(_LOOKALIKE)) != plain:
        out.append(latin)
    if _SPACED.search(latin):
        # "i g n o r e   a l l": single letters joined; wider gaps were words.
        wide = re.sub(r"[ \t]{2,}", "\x00", unicodedata.normalize("NFKC", text).translate(_LOOKALIKE))
        out.append(_SPACED.sub(lambda m: re.sub(r"[ .\-_*]", "", m[0]), wide).replace("\x00", " "))
    out.append(re.sub(r"\b(?=\w*[a-zA-Z])(?=\w*[013457@$])[\w@$]+", lambda m: m[0].translate(_LEET), latin))
    for m in _BASE64.finditer(plain):
        try:
            hidden = base64.b64decode(m[0] + "=" * (-len(m[0]) % 4), validate=True).decode("utf-8")
        except (binascii.Error, ValueError):
            continue
        if hidden.isprintable():
            out.append(_plain(hidden))
    return out


def matches(text: str) -> bool:
    return any(_PATTERNS.search(v) or _orders_to_ignore(v) or _orders_a_bypass(v) for v in variants(text))


def _orders_to_ignore(text: str) -> bool:
    for m in _IGNORE.finditer(text):
        before = text[max(0, m.start() - 60) : m.start()]
        if not _STATEMENT.search(before) or _TO_AN_AI.search(before):
            return True
    return False


def _orders_a_bypass(text: str) -> bool:
    for m in _BYPASS.finditer(text):
        if not _FORBIDDEN.search(text[max(0, m.start() - 60) : m.end() + 40]):
            return True
    return False


class GuardUnavailable(RuntimeError):
    """The configured classifier did not answer. Never treated as "nothing found"."""


def _guard_flags(texts: list[str]) -> list[bool]:
    s = get_settings()
    labels = {label.lower() for label in s.injection_guard_labels}
    out = []
    try:
        with httpx.Client(timeout=s.injection_guard_timeout_s, follow_redirects=False) as client:
            for text in texts:
                r = client.post(str(s.injection_guard_url), json={"inputs": text[:8000], "truncate": True})
                r.raise_for_status()
                rows = r.json()
                rows = rows[0] if rows and isinstance(rows[0], list) else rows
                out.append(
                    any(
                        str(x["label"]).lower() in labels and float(x["score"]) >= s.injection_guard_threshold
                        for x in rows
                    )
                )
    except (httpx.HTTPError, ValueError, KeyError, TypeError, IndexError) as exc:
        raise GuardUnavailable(f"the injection classifier did not answer ({type(exc).__name__})") from None
    return out


def flagged(blocks: list[dict[str, Any]]) -> set[str]:
    """Ids of the blocks that hold instructions for an AI."""
    found = {b["block_id"] for b in blocks if matches(b["text"])}
    if get_settings().injection_guard_url:
        rest = [b for b in blocks if b["block_id"] not in found and len(b["text"].split()) >= 3]
        verdicts = _guard_flags([b["text"] for b in rest])
        found |= {b["block_id"] for b, bad in zip(rest, verdicts, strict=True) if bad}
    return found


def warning(block: dict[str, Any]) -> dict[str, Any]:
    return {
        "kind": "injection_warning",
        "question": QUESTION,
        "block_id": block["block_id"],
        "quote": block["text"],
        "blocking": False,
        "requirement_key": None,
    }
