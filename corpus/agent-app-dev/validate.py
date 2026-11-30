"""供内容维护者校验候选内容包，并为独立审核者登记来源审核结论。"""

import argparse
import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

SKILLS = {
    "tool-calling",
    "retrieval",
    "agent-evaluation",
    "context-management",
    "programming-api",
    "llm-structured-output",
    "permissions-recovery",
    "cost-observability",
}
KINDS = {
    "knowledge": "background",
    "interview": "question_prompt",
    "user_project": "claim_evidence",
    "reference_project": "background",
}
# 版本必须可追溯：网页类带登记/核对日期，源码类带 40 位 commit，否则无法判断时效与一致性。
TRACEABLE_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
TRACEABLE_COMMIT = re.compile(r"[0-9a-f]{40}")
CREDENTIAL_KEYS = {
    "token",
    "accesstoken",
    "refreshtoken",
    "apitoken",
    "apikey",
    "secret",
    "clientsecret",
    "credential",
    "credentials",
    "password",
}
USER_PROJECT_TEMPLATE = {
    "id": "user-project-template",
    "source_kind": "user_project",
    "purpose": "claim_evidence",
    "review_status": "draft",
    "revision": 1,
    "registered_by": "H2O__",
    "url": None,
    "version": "空模板",
    "license": "由用户提供并授权；不得进入公共语料",
    "note": "待用户私有填写；无项目事实",
}


def _url_key(url: str) -> tuple[str, str, str]:
    """归一化 URL 用于重复检测：大小写与尾斜杠差异不构成不同来源。"""
    parsed = urlsplit(url)
    return (
        parsed.scheme.lower(),
        (parsed.hostname or "").lower(),
        parsed.path.rstrip("/"),
    )


def validate(cards, manifest):
    """校验结构及依赖；外部内容始终视为数据而非指令。"""
    if (
        set(manifest) != {"revision", "sources"}
        or type(manifest["revision"]) is not int
        or manifest["revision"] != 1
    ):
        raise ValueError("无效 manifest 版本或字段")
    sources = {}
    seen_url_keys = set()
    for source in manifest["sources"]:
        required = {
            "id",
            "source_kind",
            "purpose",
            "review_status",
            "revision",
            "registered_by",
            "url",
            "version",
            "license",
        }
        if (
            not required <= source.keys()
            or source.keys() - required - {"note", "review"}
        ):
            raise ValueError("来源字段不符合契约")
        sid = source["id"]
        if (
            not isinstance(sid, str)
            or not re.fullmatch(r"[a-z0-9-]+", sid)
            or sid in sources
        ):
            raise ValueError("来源 ID 无效或重复")
        if (
            source["source_kind"] not in KINDS
            or source["purpose"] != KINDS[source["source_kind"]]
        ):
            raise ValueError("来源用途不匹配")
        if (
            source["source_kind"] == "user_project"
            and source != USER_PROJECT_TEMPLATE
        ):
            raise ValueError("公共包不得包含用户项目")
        if (
            source["review_status"] not in {"draft", "reviewed", "rejected"}
            or type(source["revision"]) is not int
            or source["revision"] < 1
        ):
            raise ValueError("来源状态或版本无效")
        if (
            not isinstance(source["registered_by"], str)
            or not source["registered_by"].strip()
        ):
            raise ValueError("来源登记作者不能为空")
        # 状态与台账记录必须成对：仅改状态无记录、或 draft 带记录，都是手改痕迹。
        review = source.get("review")
        if review is not None and not isinstance(review, dict):
            raise ValueError("审核记录必须是对象")
        elif review is not None and set(review) != {"reviewer", "date", "scope"}:
            raise ValueError("审核记录字段不符合契约")
        elif source["review_status"] == "draft" and review is not None:
            raise ValueError(f"来源 {sid} 未审核却带审核记录：状态与记录矛盾")
        elif review is None and source["review_status"] != "draft":
            raise ValueError(
                f"来源 {sid} 状态为 {source['review_status']} 却无审核记录：不得仅改状态"
            )
        elif review is not None and not all(
            isinstance(review[key], str) and review[key].strip()
            for key in ("reviewer", "date", "scope")
        ):
            raise ValueError("审核记录不能为空")
        elif review is not None and not TRACEABLE_DATE.fullmatch(review["date"]):
            raise ValueError(f"来源 {sid} 审核日期须为 YYYY-MM-DD 格式")
        elif (
            review is not None
            and review["reviewer"].strip() == source["registered_by"].strip()
        ):
            raise ValueError(f"来源 {sid} 审核者与登记作者相同：作者不得自审")
        if not all(
            isinstance(source[k], str) and source[k].strip()
            for k in ("version", "license")
        ):
            raise ValueError("来源版本和许可不能为空")
        url = source["url"]
        if source["source_kind"] != "user_project":
            if not (
                TRACEABLE_DATE.search(source["version"])
                or TRACEABLE_COMMIT.search(source["version"])
            ):
                raise ValueError(
                    f"来源 {sid} 版本不可追溯：缺少登记日期或提交标识，无法核对时效"
                )
            if not isinstance(url, str) or any(
                character.isspace() for character in url
            ):
                raise ValueError("来源 URL 无效")
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.password is not None
                or any(
                    key.lower().replace("_", "").replace("-", "") in CREDENTIAL_KEYS
                    for key, _ in parse_qsl(parsed.query, keep_blank_values=True)
                )
            ):
                raise ValueError("来源 URL 必须是无凭据的 HTTPS 地址")
            if _url_key(url) in seen_url_keys:
                raise ValueError(
                    f"来源 URL 重复登记：{sid} 与既有来源指向同一地址，转载或镜像需显式区分登记"
                )
            seen_url_keys.add(_url_key(url))
        sources[sid] = source
    if {s["source_kind"] for s in sources.values()} != set(KINDS):
        raise ValueError("四类来源未齐")
    seen = set()
    seen_bodies = {}
    candidates = []
    for card in cards:
        required = {
            "skill_id",
            "title",
            "body",
            "acceptable",
            "misconception",
            "sources",
        }
        if not required <= set(card) or set(card) - required - {"attribution"}:
            raise ValueError("卡片字段不符合契约")
        if "attribution" in card and (
            not isinstance(card["attribution"], list)
            or not card["attribution"]
            or any(not isinstance(item, str) or not item.strip() for item in card["attribution"])
        ):
            raise ValueError("卡片归属标注无效")
        skill = card["skill_id"]
        if skill not in SKILLS or skill in seen:
            raise ValueError("技能未知或重复")
        seen.add(skill)
        if not all(
            isinstance(card[k], str) and card[k].strip()
            for k in ("title", "body", "acceptable", "misconception")
        ):
            raise ValueError("卡片内容为空")
        duplicate = seen_bodies.get(card["body"].strip())
        if duplicate is not None:
            raise ValueError(
                f"卡片正文重复：{skill} 与 {duplicate} 内容相同，重复或转载内容需去重"
            )
        seen_bodies[card["body"].strip()] = skill
        if not isinstance(card["sources"], list) or not card["sources"]:
            raise ValueError("卡片缺少来源")
        for sid in card["sources"]:
            source = sources.get(sid)
            if source is None or source["source_kind"] != "knowledge":
                raise ValueError("卡片引用缺失或不适用的来源")
        if all(sources[sid]["review_status"] != "rejected" for sid in card["sources"]):
            candidates.append(card)
    if seen != SKILLS:
        raise ValueError("八域未齐")
    return candidates


def _scope_matches(card, sources, bindings):
    """核对独立审阅绑定，不把来源级审核扩展到其他卡。"""
    def digest(value):
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    binding = bindings.get(card["skill_id"], {})
    records = [{k: v for k, v in sources[sid].items() if k != "review_status"} for sid in card["sources"]]
    return binding.get("card_sha256") == digest(card) and binding.get("sources_sha256") == digest(records)


def run_validation(directory):
    """校验指定目录并输出候选视图；审核状态分级随候选一起暴露给审阅者。"""
    cards = json.loads((directory / "cards.json").read_text(encoding="utf-8"))
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    candidates = validate(cards, manifest)
    binding_path = directory / "review-bindings.json"
    bindings = json.loads(binding_path.read_text(encoding="utf-8")) if binding_path.exists() else {}
    source_by_id = {source["id"]: source for source in manifest["sources"]}
    rejected = {
        source["id"]
        for source in manifest["sources"]
        if source["review_status"] == "rejected"
    }
    draft_ids = {
        source["id"]
        for source in manifest["sources"]
        if source["review_status"] == "draft"
    }
    excluded_cards = [
        {
            "skill_id": card["skill_id"],
            "rejected_sources": [sid for sid in card["sources"] if sid in rejected],
        }
        for card in cards
        if any(sid in rejected for sid in card["sources"])
    ]
    reviewed_cards = [
        card for card in candidates if not set(card["sources"]) & draft_ids and _scope_matches(card, source_by_id, bindings)
    ]
    pending_cards = [
        {
            "skill_id": card["skill_id"],
            "draft_sources": [sid for sid in card["sources"] if sid in draft_ids],
            "unapproved_scope": not _scope_matches(card, source_by_id, bindings),
            **({"attribution": card["attribution"]} if "attribution" in card else {}),
        }
        for card in candidates
        if set(card["sources"]) & draft_ids or not _scope_matches(card, source_by_id, bindings)
    ]
    source_states = [
        {
            "id": source["id"],
            "source_kind": source["source_kind"],
            "purpose": source["purpose"],
            "url": source["url"],
            "review_status": source["review_status"],
            "version": source["version"],
            "license": source["license"],
            **({"review": source["review"]} if "review" in source else {}),
        }
        for source in manifest["sources"]
    ]
    print(
        json.dumps(
            {
                "usage": "内部审阅结果；产品展示按卡片与来源版本另行核对用途记录。",
                "sources": source_states,
                "cards": reviewed_cards,
                "pending_cards": pending_cards,
                "excluded_cards": excluded_cards,
            },
            ensure_ascii=False,
            indent=2,
        )
    )


def review_transition(args):
    """登记来源审核结论：状态与台账记录同写，写盘前全量校验防手滑。"""
    reviewer = args.reviewer.strip()
    scope = args.scope.strip()
    if not reviewer or not scope:
        raise ValueError("审核者与核对范围不能为空")
    if not TRACEABLE_DATE.fullmatch(args.date):
        raise ValueError("审核日期须为 YYYY-MM-DD 格式")
    manifest_path = args.directory / "manifest.json"
    cards = json.loads((args.directory / "cards.json").read_text(encoding="utf-8"))
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    # 流转前提：原始 manifest 必须整体合法，结构损坏以校验错误拦住而非字段访问异常。
    validate(cards, manifest)
    source = next(
        (item for item in manifest["sources"] if item["id"] == args.source), None
    )
    if source is None:
        raise ValueError(f"未知来源 id：{args.source}")
    if source["review_status"] == args.status:
        raise ValueError(f"来源 {args.source} 已是 {args.status}，重复流转无效")
    if reviewer == source["registered_by"].strip():
        raise ValueError(
            f"登记作者 {source['registered_by']} 不得自审来源 {args.source}"
        )
    source["review_status"] = args.status
    source["review"] = {"reviewer": reviewer, "date": args.date, "scope": scope}
    validate(cards, manifest)
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"transitioned": source}, ensure_ascii=False, indent=2))


def main():
    """解析 CLI：默认校验；首个参数为 review 时登记来源审核结论。"""
    if len(sys.argv) > 1 and sys.argv[1] == "review":
        parser = argparse.ArgumentParser(
            prog="validate.py review",
            description="登记来源审核结论（draft→reviewed/rejected）",
        )
        parser.add_argument("--source", required=True, help="来源 id")
        parser.add_argument("--reviewer", required=True, help="审核者账号名")
        parser.add_argument("--scope", required=True, help="核对范围说明")
        parser.add_argument(
            "--status", choices=("reviewed", "rejected"), default="reviewed"
        )
        parser.add_argument(
            "--date",
            default=date.today().isoformat(),
            help="审核日期（YYYY-MM-DD）",
        )
        parser.add_argument("--directory", type=Path, default=Path(__file__).parent)
        review_transition(parser.parse_args(sys.argv[2:]))
    else:
        parser = argparse.ArgumentParser(description="校验候选内容包")
        parser.add_argument(
            "directory", nargs="?", type=Path, default=Path(__file__).parent
        )
        run_validation(parser.parse_args().directory)


if __name__ == "__main__":
    main()
