"""AI orchestration: provider selection, validated structured output, grounding checks, graceful fallback."""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from pydantic import ValidationError

from app.ai.base import AIInvalidResponse, AIProvider, AIProviderError, AIUnavailable
from app.ai.ollama_cloud import OllamaCloudProvider
from app.ai.ollama_local import OllamaLocalProvider
from app.ai.prompts import FEATURE_SYSTEM_PROMPT, SYSTEM_PROMPT, build_feature_payload, build_feature_prompt, build_payload, build_user_prompt
from app.ai.schemas import AIAnalysis, FeatureIdeas
from app.config import Settings


@dataclass
class AIResult:
    status: str  # ok | unavailable | invalid_response | disabled
    provider: str
    model: str
    analysis: dict | None = None
    error: str | None = None
    duration_ms: int = 0
    warnings: list[str] = field(default_factory=list)


def get_provider(settings: Settings) -> AIProvider | None:
    name = settings.ai_provider
    if name in ("ollama_local", "ollama"):
        return OllamaLocalProvider(settings)
    if name == "ollama_cloud":
        return OllamaCloudProvider(settings)
    return None  # "none" or unknown -> AI disabled


# Statements the AI must never make. Sentences matching are removed.
FORBIDDEN = [
    re.compile(r"\b(is|are|was|were)\s+(actively\s+)?(looking|searching|planning|ready|willing|eager)\s+(to|for)\b", re.I),
    re.compile(r"\b(will|would|is going to|is likely to|plans? to|wants? to|intends? to|needs? to buy)\s+(buy|purchase|hire|pay|invest|sign)\b", re.I),
    re.compile(r"\b(buying|purchasing|purchase)\s+intent\b(?!.*(unverified|not|no evidence))", re.I),
    re.compile(r"\b(monthly|weekly|daily)\s+(visitors|traffic|users)\b", re.I),
    re.compile(r"\bconversion rate (of|is|at)\b", re.I),
    re.compile(r"\branks?\s+(#|number|position|on page)\s*\d", re.I),
    re.compile(r"\b(guaranteed|guarantee[sd]?)\b", re.I),
    re.compile(r"\blosing\s+(\$|₹|€|£)?\s*\d", re.I),
]
NUM_RE = re.compile(r"\d+(?:\.\d+)?")


def _numbers_in(text: str) -> set[str]:
    return set(NUM_RE.findall(text))


def _clean_text(text: str, allowed_numbers: set[str], warnings: list[str]) -> str:
    """Drop sentences with forbidden claims or numbers that are not in the scanner data."""
    if not text:
        return text
    kept = []
    for sent in re.split(r"(?<=[.!?])\s+", text):
        if any(p.search(sent) for p in FORBIDDEN):
            warnings.append(f"Removed unsupported claim: \"{sent[:80]}\"")
            continue
        nums = {n for n in _numbers_in(sent) if not (n.isdigit() and int(n) <= 10)}
        if nums - allowed_numbers:
            warnings.append(f"Removed sentence containing numbers not in scan data: \"{sent[:80]}\"")
            continue
        kept.append(sent)
    return " ".join(kept).strip()


def ground_analysis(analysis: AIAnalysis, payload: dict) -> tuple[dict, list[str]]:
    """Make sure the AI only references known ids and introduces no unsupported numbers or intent claims."""
    warnings: list[str] = []
    sig_ids = {s["signal_id"] for s in payload["signals"]}
    opp_ids = {o["opportunity_id"] for o in payload["opportunities"]}
    allowed = _numbers_in(json.dumps(payload))
    out = analysis.model_dump()
    out["executive_summary"] = _clean_text(out["executive_summary"], allowed, warnings)
    groups = []
    for g in out["signal_groups"]:
        g["signal_ids"] = [i for i in g["signal_ids"] if i in sig_ids]
        if not g["signal_ids"]:
            warnings.append(f"Dropped signal group '{g['title'][:40]}' (no valid signal ids)")
            continue
        g["underlying_problem"] = _clean_text(g["underlying_problem"], allowed, warnings)
        groups.append(g)
    out["signal_groups"] = groups
    insights, seen = [], set()
    for ins in out["opportunity_insights"]:
        if ins["opportunity_id"] not in opp_ids or ins["opportunity_id"] in seen:
            warnings.append(f"Dropped insight for unknown/duplicate opportunity '{ins['opportunity_id'][:40]}'")
            continue
        seen.add(ins["opportunity_id"])
        ins["interpretation"] = _clean_text(ins["interpretation"], allowed, warnings)
        ins["outreach_angle"] = _clean_text(ins["outreach_angle"], allowed, warnings)
        ins["recommended_next_steps"] = [s for s in (_clean_text(x, allowed, warnings) for x in ins["recommended_next_steps"]) if s]
        insights.append(ins)
    out["opportunity_insights"] = insights
    out["caveats"] = [c for c in (_clean_text(x, allowed, warnings) for x in out["caveats"]) if c]
    return out, warnings


def parse_model_json(raw: str) -> AIAnalysis:
    text = (raw or "").strip()
    if not text:
        raise AIInvalidResponse("Model returned an empty response")
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    if not text.startswith("{"):
        i, j = text.find("{"), text.rfind("}")
        if i == -1 or j <= i:
            raise AIInvalidResponse("Model response contained no JSON object")
        text = text[i:j + 1]
    try:
        return AIAnalysis.model_validate(json.loads(text))
    except json.JSONDecodeError as exc:
        raise AIInvalidResponse(f"Malformed JSON from model: {exc}") from exc
    except ValidationError as exc:
        raise AIInvalidResponse(f"Model JSON did not match the schema: {str(exc).splitlines()[0]}") from exc


async def run_ai_analysis(settings: Settings, report: dict, provider: AIProvider | None = None) -> AIResult:
    provider = provider or get_provider(settings)
    if provider is None:
        return AIResult("disabled", settings.ai_provider, "", error="AI provider disabled (AI_PROVIDER=none)")
    started = time.monotonic()
    ms = lambda: int((time.monotonic() - started) * 1000)
    st = await provider.status()
    if not st.ready:
        return AIResult("unavailable", provider.name, provider.model, error=st.message, duration_ms=ms())
    payload = build_payload(report)
    if not payload["signals"] and not payload["opportunities"]:
        return AIResult("unavailable", provider.name, provider.model, error="Nothing to interpret: no non-observational signals were detected.", duration_ms=ms())
    schema = AIAnalysis.model_json_schema()
    user = build_user_prompt(payload)
    repair = None
    last_err = "unknown"
    for attempt in range(2):
        try:
            raw = await provider.generate_json(SYSTEM_PROMPT, user, schema, repair_note=repair)
            analysis = parse_model_json(raw)
            grounded, warnings = ground_analysis(analysis, payload)
            return AIResult("ok", provider.name, provider.model, analysis=grounded, duration_ms=ms(), warnings=warnings)
        except AIInvalidResponse as exc:
            last_err = str(exc)
            repair = f"Your previous reply was rejected: {last_err}. Reply again with ONLY one valid JSON object matching the schema."
        except AIUnavailable as exc:
            return AIResult("unavailable", provider.name, provider.model, error=str(exc), duration_ms=ms())
        except AIProviderError as exc:
            return AIResult("unavailable", provider.name, provider.model, error=str(exc), duration_ms=ms())
    return AIResult("invalid_response", provider.name, provider.model, error=last_err, duration_ms=ms())


def ground_features(parsed: FeatureIdeas, payload: dict) -> tuple[list[dict], list[str]]:
    """Drop ideas for features already present, unknown ids, duplicates, unsupported numbers/intent claims."""
    warnings: list[str] = []
    allowed = _numbers_in(json.dumps(payload))
    present = {k for k, v in payload["feature_inventory"].items() if v["present"]}
    sig_ids = {s["signal_id"] for s in payload["signals"]}
    cats = set(payload["allowed_categories"])
    out, seen = [], set()
    for idea in parsed.ideas:
        d = idea.model_dump()
        cat = d["category"] if d["category"] in cats else "other"
        d["category"] = cat
        if cat in present:
            warnings.append(f"Dropped idea '{d['title'][:50]}': {cat} is already present on the site")
            continue
        key = (cat, re.sub(r"\W+", " ", d["title"].lower()).strip())
        if key in seen or (cat != "other" and any(k[0] == cat for k in seen)):
            warnings.append(f"Dropped duplicate idea '{d['title'][:50]}'")
            continue
        for f in ("why_it_fits", "what_to_build", "expected_benefit"):
            d[f] = _clean_text(d[f], allowed, warnings)
        if not d["why_it_fits"] or not d["what_to_build"]:
            warnings.append(f"Dropped idea '{d['title'][:50]}' after removing unsupported statements")
            continue
        d["related_signal_ids"] = [i for i in d["related_signal_ids"] if i in sig_ids]
        d["source"] = "ai"
        seen.add(key)
        out.append(d)
    return out, warnings


async def run_ai_features(settings: Settings, report: dict, provider: AIProvider | None = None) -> dict:
    """Second AI call: site-specific feature ideas. Never raises; always returns a status dict."""
    provider = provider or get_provider(settings)
    base = {"status": "disabled", "provider": settings.ai_provider, "model": "", "ideas": [], "warnings": [], "error": None, "duration_ms": 0}
    if provider is None:
        return {**base, "error": "AI provider disabled (AI_PROVIDER=none)"}
    base.update(provider=provider.name, model=provider.model)
    started = time.monotonic()
    ms = lambda: int((time.monotonic() - started) * 1000)
    st = await provider.status()
    if not st.ready:
        return {**base, "status": "unavailable", "error": st.message, "duration_ms": ms()}
    if not report.get("business_profile") or not report.get("pages_scanned"):
        return {**base, "status": "unavailable", "error": "Not enough scanned content to suggest features.", "duration_ms": ms()}
    payload = build_feature_payload(report)
    user = build_feature_prompt(payload)
    schema = FeatureIdeas.model_json_schema()
    repair, last = None, "unknown"
    for _ in range(2):
        try:
            raw = await provider.generate_json(FEATURE_SYSTEM_PROMPT, user, schema, repair_note=repair)
            text = re.sub(r"^```(?:json)?\s*|\s*```$", "", (raw or "").strip())
            if not text.startswith("{") and "{" in text and "}" in text:
                text = text[text.find("{"):text.rfind("}") + 1]
            if not text:
                raise AIInvalidResponse("Model returned an empty response")
            try:
                parsed = FeatureIdeas.model_validate(json.loads(text))
            except (json.JSONDecodeError, ValidationError) as exc:
                raise AIInvalidResponse(f"Invalid feature JSON: {str(exc).splitlines()[0]}") from exc
            ideas, warnings = ground_features(parsed, payload)
            return {**base, "status": "ok", "ideas": ideas, "warnings": warnings, "duration_ms": ms()}
        except AIInvalidResponse as exc:
            last = str(exc)
            repair = f"Your previous reply was rejected: {last}. Reply again with ONLY one valid JSON object matching the schema."
        except AIProviderError as exc:
            return {**base, "status": "unavailable", "error": str(exc), "duration_ms": ms()}
    return {**base, "status": "invalid_response", "error": last, "duration_ms": ms()}
