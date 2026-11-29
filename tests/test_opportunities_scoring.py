import pytest

from app.intelligence.opportunities import INTENT_NOTE, RULES, build_opportunities
from app.intelligence.scoring import WEIGHTS, overall_score, score_opportunity, tier_for
from app.intelligence.signals import CATALOG, Signal, SignalCollector


def sig(stype, *, severity=None, confidence=None, pages=1, url="https://x.com/", obs="observed"):
    d = CATALOG[stype]
    return Signal("SIG-001", d.category, stype, d.title, d.description, {"url": url, "observation": obs}, severity or d.severity,
                  confidence if confidence is not None else d.confidence, pages, "2026-01-01T00:00:00+00:00", d.finding_type, d.scope)


def numbered(*signals):
    for i, s in enumerate(signals, 1):
        s.signal_id = f"SIG-{i:03d}"
    return list(signals)


def test_weights_sum_to_one_and_match_spec():
    assert WEIGHTS == {"problem_severity": 0.30, "evidence_confidence": 0.30, "service_relevance": 0.25, "scope_of_impact": 0.15}
    assert abs(sum(WEIGHTS.values()) - 1) < 1e-9


@pytest.mark.parametrize("score,tier", [(100, "High-priority opportunity"), (80, "High-priority opportunity"), (79.9, "Good opportunity"), (60, "Good opportunity"),
                                         (59.9, "Moderate opportunity"), (40, "Moderate opportunity"), (39.9, "Low-priority opportunity"), (0, "Low-priority opportunity")])
def test_tier_boundaries(score, tier):
    assert tier_for(score) == tier


def test_score_is_deterministic_bounded_and_explained():
    signals = numbered(sig("missing_meta_description", pages=5), sig("duplicate_title", pages=3))
    a = score_opportunity(signals, 0.95, 6, 5)
    b = score_opportunity(signals, 0.95, 6, 5)
    assert a.total == b.total and 0 <= a.total <= 100
    assert set(a.dimensions) == set(WEIGHTS)
    for name, d in a.dimensions.items():
        assert d["weight"] == WEIGHTS[name] and d["explanation"] and abs(d["weighted"] - d["value"] * d["weight"]) < 0.02
    assert abs(sum(d["weighted"] for d in a.dimensions.values()) - a.total) < 0.1


def test_more_severe_and_wider_problems_score_higher():
    low = score_opportunity(numbered(sig("missing_canonical", pages=1)), 0.9, 4, 10).total
    high = score_opportunity(numbered(sig("missing_viewport", pages=10, severity="high"), sig("mobile_horizontal_overflow", severity="high")), 0.9, 4, 10).total
    assert high > low


def test_recommendations_score_below_equivalent_confirmed_issues():
    confirmed = sig("missing_meta_description", severity="medium", confidence=0.9)
    rec = sig("thin_content", severity="medium", confidence=0.9)
    assert score_opportunity(numbered(confirmed), 0.9, 1, 1).total > score_opportunity(numbered(rec), 0.9, 1, 1).total


def test_lower_confidence_lowers_score():
    hi = score_opportunity(numbered(sig("missing_title", confidence=0.99)), 0.9, 1, 1).total
    lo = score_opportunity(numbered(sig("missing_title", confidence=0.3)), 0.9, 1, 1).total
    assert hi > lo


def test_ai_cannot_influence_scores():
    """Scoring functions take only signals and rule constants."""
    import inspect
    params = inspect.signature(score_opportunity).parameters
    assert list(params) == ["signals", "relevance", "coverage_target", "pages_scanned"]


def test_each_signal_type_belongs_to_exactly_one_rule():
    seen = {}
    for r in RULES:
        for t in r.signal_types:
            assert t not in seen, f"{t} in {seen.get(t)} and {r.rule_id}"
            assert t in CATALOG
            seen[t] = r.rule_id
    unmapped = [k for k, d in CATALOG.items() if d.finding_type != "observation" and k not in seen]
    assert not unmapped


def test_spec_example_real_estate_maps_to_expected_services():
    signals = numbered(sig("missing_viewport", severity="high", pages=4), sig("no_enquiry_workflow"), sig("missing_meta_description", pages=4),
                       sig("no_booking_detected"), sig("duplicate_title", pages=3))
    opps = {o.rule_id: o for o in build_opportunities(signals, 4)}
    assert {"mobile_experience", "conversion_enquiry", "seo_foundations", "booking_system"} <= set(opps)
    assert "SEO" in opps["seo_foundations"].service and "booking" in opps["booking_system"].service.lower()


def test_opportunities_are_deduplicated_ranked_and_signal_unique():
    signals = numbered(*[sig(t, pages=3) for t in ("missing_title", "missing_meta_description", "missing_canonical", "slow_response", "broken_internal_link")])
    opps = build_opportunities(signals, 3)
    assert [o.rank for o in opps] == list(range(1, len(opps) + 1))
    assert [o.score for o in opps] == sorted((o.score for o in opps), reverse=True)
    all_ids = [i for o in opps for i in o.signal_ids]
    assert len(all_ids) == len(set(all_ids))
    assert len({o.rule_id for o in opps}) == len(opps)


def test_purchase_intent_always_unverified_and_layers_present():
    opps = build_opportunities(numbered(sig("missing_viewport", severity="high")), 1)
    o = opps[0]
    assert o.purchase_intent == INTENT_NOTE and "Unverified" in o.purchase_intent
    assert o.confirmed_problem.startswith("Confirmed") and o.inferred_implication and o.potential_opportunity and o.evidence
    assert o.evidence[0]["observation"] == "observed"


def test_chatbot_opportunity_needs_real_friction_signals():
    only_chat = numbered(sig("no_chat_or_messaging_detected"))
    assert not [o for o in build_opportunities(only_chat, 3) if o.rule_id == "support_automation"]
    with_friction = numbered(sig("no_chat_or_messaging_detected"), sig("no_enquiry_workflow"))
    assert [o for o in build_opportunities(with_friction, 3) if o.rule_id == "support_automation"]


def test_observations_never_create_opportunities():
    obs = numbered(sig("cms_detected"), sig("analytics_detected"), sig("chat_widget_detected"))
    assert build_opportunities(obs, 3) == []


def test_possible_recommendations_are_labelled_as_such():
    o = build_opportunities(numbered(sig("no_booking_detected")), 1)[0]
    assert "Possible (heuristic, not confirmed as a problem)" in o.confirmed_problem and o.score < 60


def test_overall_score_formula():
    assert overall_score([]) == 0
    assert overall_score([80]) == 80
    assert overall_score([90, 60, 30, 10]) == round(0.6 * 90 + 0.4 * (90 + 60 + 30) / 3, 1)


def test_site_level_signal_counts_as_full_scope():
    s_site = numbered(sig("missing_sitemap"))
    assert score_opportunity(s_site, 0.9, 1, 50).dimensions["scope_of_impact"]["value"] >= 70
