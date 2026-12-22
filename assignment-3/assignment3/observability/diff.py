"""Compare immutable snapshots by domain identity, independent of list order."""

from assignment1.argumentation import SUCCESSFULLY_CLOSED

from integration.planning import Engineering
from integration.storage import Store

from .schema import ChangeSet, RevisionDiff


def _index(items):
    return {item.id: item.model_dump(mode="json") for item in items}


def _snapshot(board):
    eng = board.engineering or Engineering()
    spec = eng.requirements or eng.design
    design = eng.design or spec
    candidates = _index(board.options)
    funnel = board.deliberation and board.deliberation.funnel_state
    if funnel:
        for key in funnel.active_candidates:
            candidates.setdefault(key, {"id": key})["funnel_status"] = "active"
        for key in funnel.eliminated_candidates:
            candidates.setdefault(key, {"id": key})["funnel_status"] = "eliminated"
    tasks = _index(eng.plan.tasks) if eng.plan else {}
    for row in eng.schedule_rows:
        tasks.setdefault(row.task_id, {})["schedule"] = row.model_dump()
    for key, progress in eng.tasks.items():
        tasks.setdefault(key, {})["status"] = progress.status
    return dict(
        candidates=candidates,
        objections=_index(board.objections),
        requirements=_index(spec.requirements) if spec else {},
        modules=_index(design.modules) if design else {},
        tasks=tasks,
    )


def _changes(old, new):
    return ChangeSet(
        added={k: v for k, v in new.items() if k not in old},
        removed={k: v for k, v in old.items() if k not in new},
        changed={
            k: {"before": old[k], "after": v} for k, v in new.items() if k in old and old[k] != v
        },
    )


def diff_revisions(store: Store, run_id: str, rev_a: int, rev_b: int) -> RevisionDiff:
    old = _snapshot(store.board(run_id, rev_a))
    new = _snapshot(store.board(run_id, rev_b))
    changes = {key: _changes(old[key], new[key]) for key in old}
    closed = [
        key
        for key, pair in changes["objections"].changed.items()
        if pair["before"]["status"] not in SUCCESSFULLY_CLOSED
        and pair["after"]["status"] in SUCCESSFULLY_CLOSED
    ]
    return RevisionDiff(
        run_id=run_id, from_rev=rev_a, to_rev=rev_b, closed_objections=closed, **changes
    )
