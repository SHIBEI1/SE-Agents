"""诊断：抓失败局 score_feedback 的真实输出，逐字段看为什么校验不过。"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402
from assignment1 import deliberation as rules  # noqa: E402
from assignment1 import trade_study  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from openai import OpenAI  # noqa: E402

from integration import prompts  # noqa: E402
from integration.schemas import canonical  # noqa: E402
from integration.service import Service  # noqa: E402

load_dotenv(ROOT / ".env", encoding="utf-8-sig")

RUN_ID = sys.argv[1] if len(sys.argv) > 1 else "e08ae6d67ffe"
REVISION = int(sys.argv[2]) if len(sys.argv) > 2 else 18
ROLE = sys.argv[3] if len(sys.argv) > 3 else "pm"
N = int(sys.argv[4]) if len(sys.argv) > 4 else 4


def main() -> None:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    model_name = os.environ.get("DEEPSEEK_MODEL", "").strip() or "deepseek-flash"
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    client = OpenAI(api_key=key, base_url="https://api.deepseek.com", max_retries=2, timeout=120.0,
                    http_client=httpx.Client(proxy=proxy, timeout=120.0) if proxy else None)

    service = Service(ROOT / "data")
    config = service.config(RUN_ID)
    board = service.store.board(RUN_ID, REVISION)
    ledger = board.deliberation
    options = {item.id: item for item in rules.shortlisted(board)}
    target_map = trade_study.targets(board, config.max_score_rounds)
    ids = target_map[ROLE]
    refs = ids[:3]
    batch = [options[ref] for ref in refs]
    relevant = set().union(*(trade_study.evidence_ids(board, item) for item in batch))
    payload = {
        "round": ledger.score_round + 1,
        "options": [item.model_dump() for item in batch],
        "own_assessments": [trade_study.role_scores(board, item)[ROLE].model_dump() for item in batch],
        "disagreement": [ledger.score_summaries[ref].model_dump() for ref in refs],
        "allowed_conditions": {ref: rules.condition_status(board, ref) for ref in refs},
        "objections": [item.model_dump(exclude={"transitions"}) for item in board.objections if item.option_id in refs],
        "evidence": [item.model_dump() for item in board.evidence if item.id in relevant],
        "rubric": rules.scoring_rubric(config.weights),
    }
    system = (f"{prompts.BASE}\n{prompts.ROLES[ROLE]}\n{prompts.TASKS['score_feedback']}"
              "\nJSON Schema: " + canonical(trade_study.ReassessmentBatch.model_json_schema()))
    reg_ev = trade_study.evidence_ids(board, batch[0])
    print(f"role={ROLE} refs={refs} 已登记证据={sorted(reg_ev)}", flush=True)
    print(f"backing_text[0]={trade_study.backing_text(batch[0], board)[0][:120]!r}\n", flush=True)

    for i in range(N):
        try:
            comp = client.chat.completions.create(
                model=model_name,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": canonical(payload)}],
                response_format={"type": "json_object"}, max_tokens=16384,
                extra_body={"thinking": {"type": "disabled"}},
            )
        except Exception as exc:
            print(f"[{i}] 调用失败 {exc}", flush=True)
            continue
        raw = comp.choices[0].message.content or ""
        try:
            reply = trade_study.ReassessmentBatch.model_validate_json(raw)
        except Exception as exc:
            print(f"[{i}] JSON 解析失败: {str(exc)[:120]}", flush=True)
            continue
        for row in reply.options:
            opt = next(o for o in batch if o.id == row.assessment.option_id)
            prev = trade_study.role_scores(board, opt)[ROLE]
            ch = trade_study.changes(prev, row.assessment)
            q = row.basis_quote or ""
            grounded = trade_study._quote_grounded(q, trade_study.backing_text(opt, board))
            ev_bad = set(row.evidence_ids) - reg_ev
            print(f"[{i}] {row.assessment.option_id} changes={ch}", flush=True)
            print(f"    basis_quote={q!r}", flush=True)
            print(f"    grounded={grounded} evidence_ids={row.evidence_ids} 未登记={sorted(ev_bad)}", flush=True)
            try:
                trade_study.validate_reassessment(board, ROLE, batch, reply)
                print("    => PASS", flush=True)
            except Exception as exc:
                print(f"    => FAIL: {exc}", flush=True)
    client.close()


if __name__ == "__main__":
    main()
