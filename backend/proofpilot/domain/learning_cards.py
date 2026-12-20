"""读取课程卡当前来源状态，供登录用户学习。"""

import hashlib
import json
from pathlib import Path

from proofpilot.domain.sources import admitted_to_catalog

CORPUS = Path(__file__).resolve().parents[3] / "corpus" / "agent-app-dev"


def _digest(value: dict | list[dict]) -> str:
    """对审核时的卡片和来源记录计算稳定摘要。"""
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def get_learning_card(skill_id: str) -> dict | None:
    """只返回每项来源均已审核且附带归属的当前卡片。"""
    try:
        cards = json.loads((CORPUS / "cards.json").read_text(encoding="utf-8"))
        manifest = json.loads((CORPUS / "manifest.json").read_text(encoding="utf-8"))
        bindings = json.loads((CORPUS / "review-bindings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    cards_by_id = [card for card in cards if card.get("skill_id") == skill_id]
    if len(cards_by_id) != 1:
        return None
    card = cards_by_id[0]
    binding = bindings.get(skill_id)
    if not binding:
        return None
    # Internal review and product display can cover different revisions of the same card.
    display_review = binding.get("display_review")
    if not isinstance(display_review, dict):
        return None
    card_digest = _digest(card)
    if binding.get("card_sha256") != card_digest or display_review.get("card_sha256") != card_digest:
        return None
    refs = card.get("sources")
    attribution = card.get("attribution")
    if not isinstance(refs, list) or not refs or not isinstance(attribution, list) or not attribution:
        return None
    sources = manifest["sources"]
    approved = []
    reviewed_records = []
    for sid in refs:
        matching = [source for source in sources if source.get("id") == sid]
        if len(matching) != 1:
            return None
        source = matching[0]
        review = source.get("review")
        if (
            source.get("source_kind") != "knowledge"
            or source.get("purpose") != "background"
            or not admitted_to_catalog(source)
            or not isinstance(review, dict)
        ):
            return None
        if not all(isinstance(review.get(key), str) and review[key].strip() for key in ("reviewer", "date", "scope")):
            return None
        if review["reviewer"] == source.get("registered_by"):
            return None
        reviewed_records.append({key: value for key, value in source.items() if key != "review_status"})
        approved.append({key: source.get(key) for key in ("id", "url", "version", "license")})
    sources_digest = _digest(reviewed_records)
    if binding.get("sources_sha256") != sources_digest or display_review.get("sources_sha256") != sources_digest:
        return None
    return {key: card[key] for key in ("skill_id", "title", "body", "acceptable", "misconception", "attribution")} | {"sources": approved}
