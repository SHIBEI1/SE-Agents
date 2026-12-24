"""定向真实模型验证：真实模型生成 score_feedback，套用新校验。

绕过 store 的预算/计时（失败任务预算已耗尽），直接用生产同款提示词和
JSON Schema 调用 DeepSeek，拿到真实 ReassessmentBatch 后执行
validate_reassessment，确认改写型 basis_quote 现在能通过。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from assignment1 import deliberation as rules  # noqa: E402
from assignment1 import trade_study  # noqa: E402
from dotenv import load_dotenv  # noqa: E402
from openai import OpenAI  # noqa: E402

from integration import prompts  # noqa: E402
from integration.schemas import ROLE_NAMES, canonical  # noqa: E402
from integration.service import Service  # noqa: E402

load_dotenv(ROOT / ".env", encoding="utf-8-sig")

RUN_ID = sys.argv[1] if len(sys.argv) > 1 else "09d08c44392e"
REVISION = int(sys.argv[2]) if len(sys.argv) > 2 else 18


def main() -> None:
    key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise SystemExit("请先设置 DEEPSEEK_API_KEY。")
    model_name = os.environ.get("DEEPSEEK_MODEL", "").strip() or "deepseek-flash"
    # 本机访问外网需走系统代理；httpx 默认不读环境变量，这里显式配置并延长超时。
    proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
    client = OpenAI(
        api_key=key,
        base_url="https://api.deepseek.com",
        max_retries=2,
        timeout=120.0,
        http_client=__import__("httpx").Client(proxy=proxy, timeout=120.0) if proxy else None,
    )

    service = Service(ROOT / "data")
    config = service.config(RUN_ID)
    board = service.store.board(RUN_ID, REVISION)
    ledger = board.deliberation
    options = {item.id: item for item in rules.shortlisted(board)}
    target_map = trade_study.targets(board, config.max_score_rounds)
    print(f"run={RUN_ID} rev={REVISION} 目标角色={list(target_map)}", flush=True)
    if not target_map:
        print("该版本无复核目标（评分无分歧），无法定向复现。", flush=True)
        return

    passed = failed = 0
    for role, ids in target_map.items():
        for offset in range(0, len(ids), 3):
            refs = ids[offset:offset + 3]
            batch = [options[ref] for ref in refs]
            relevant = set().union(*(trade_study.evidence_ids(board, item) for item in batch))
            payload = {
                "round": ledger.score_round + 1,
                "options": [item.model_dump() for item in batch],
                "own_assessments": [trade_study.role_scores(board, item)[role].model_dump()
                                    for item in batch],
                "disagreement": [ledger.score_summaries[ref].model_dump() for ref in refs],
                "allowed_conditions": {ref: rules.condition_status(board, ref) for ref in refs},
                "objections": [
                    item.model_dump(exclude={"transitions"})
                    for item in board.objections if item.option_id in refs
                ],
                "evidence": [item.model_dump() for item in board.evidence if item.id in relevant],
                "rubric": rules.scoring_rubric(config.weights),
            }
            system = (
                f"{prompts.BASE}\n{prompts.ROLES[role]}\n{prompts.TASKS['score_feedback']}"
                "\nJSON Schema: " + canonical(trade_study.ReassessmentBatch.model_json_schema())
            )
            completion = client.chat.completions.create(
                model=model_name,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "content": canonical(payload)},
                ],
                response_format={"type": "json_object"},
                max_tokens=config.max_output_tokens,
                extra_body={"thinking": {"type": "disabled"}},
            )
            raw = completion.choices[0].message.content or ""
            try:
                reply = trade_study.ReassessmentBatch.model_validate_json(raw)
                trade_study.validate_reassessment(board, role, batch, reply)
            except Exception as exc:  # noqa: BLE001
                failed += 1
                print(f"[FAIL] {ROLE_NAMES[role]} {refs}: {exc}", flush=True)
                print("  raw:", raw[:400].replace("\n", " "), flush=True)
                continue
            passed += 1
            for row in reply.options:
                print(
                    f"[PASS] {ROLE_NAMES[role]} {row.assessment.option_id} "
                    f"basis_quote={(row.basis_quote or '')[:36]!r} evidence={row.evidence_ids}",
                    flush=True,
                )
    print(f"\n定向验证结果：PASS={passed} FAIL={failed}", flush=True)
    client.close()


if __name__ == "__main__":
    main()
