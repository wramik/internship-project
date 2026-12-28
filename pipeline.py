"""Pure state-machine helpers for the Task 7 company pipeline.

This module deliberately has no database, browser, HTTP, or subprocess dependencies.
"""

from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

STAGES: Tuple[str, ...] = ("enrich", "record", "link")
STAGE_INDEX = {stage: index for index, stage in enumerate(STAGES)}


def _value(row: Any, key: str, default: Any = None) -> Any:
    if isinstance(row, Mapping):
        return row.get(key, default)
    return getattr(row, key, default)


def address_complete(row: Any) -> bool:
    """Return True only when all four Task 3 address fields are non-empty."""
    required = ("postcode", "city", "street", "house_no")
    return all(str(_value(row, field, "") or "").strip() for field in required)


def has_website(row: Any) -> bool:
    return bool(str(_value(row, "web", "") or "").strip())


def is_no_website(row: Any) -> bool:
    status = _value(row, "status")
    try:
        if status is not None and int(status) == 5:
            return True
    except (TypeError, ValueError):
        pass
    return not has_website(row)


def has_video(row: Any) -> bool:
    """Check the videos-row marker when available, otherwise use video_url."""
    marker = _value(row, "has_video_row", None)
    if marker is not None:
        return bool(marker)
    marker = _value(row, "video_row_exists", None)
    if marker is not None:
        return bool(marker)
    return bool(str(_value(row, "video_url", "") or "").strip())


def is_due(stage: str, row: Any) -> bool:
    """Pure stage gate calculated only from the current companies/videos row."""
    if stage == "enrich":
        status = _value(row, "status")
        try:
            status_is_ok = status is not None and int(status) == 0
        except (TypeError, ValueError):
            status_is_ok = False
        return not status_is_ok or not address_complete(row)

    if stage == "record":
        return not has_video(row)

    if stage == "link":
        token = str(_value(row, "link_token", "") or "").strip()
        return has_video(row) and not token

    raise ValueError("Unknown pipeline stage: {!r}".format(stage))


def state_detail(state: Optional[Mapping[str, Any]]) -> Dict[str, Any]:
    if not state:
        return {}
    detail = state.get("detail") or {}
    if isinstance(detail, str):
        # The repository normally decodes JSONB. Keep this helper defensive for tests.
        import json
        try:
            detail = json.loads(detail)
        except (TypeError, ValueError):
            detail = {}
    return detail if isinstance(detail, dict) else {}


def is_terminal_state(state: Optional[Mapping[str, Any]]) -> bool:
    """Task 7 terminal states: done and skipped; failed/running are retryable."""
    return bool(state and state.get("status") in ("done", "skipped"))


def effective_stages(
    stages: Optional[Sequence[str]] = None,
    from_stage: Optional[str] = None,
    force_stage: Optional[str] = None,
) -> List[str]:
    requested = list(stages or STAGES)
    unknown = [stage for stage in requested if stage not in STAGES]
    if unknown:
        raise ValueError("Unknown stage(s): {}".format(", ".join(unknown)))
    if len(set(requested)) != len(requested):
        raise ValueError("Stages must not contain duplicates")
    selected = [stage for stage in STAGES if stage in requested]

    if from_stage is not None:
        if from_stage not in STAGES:
            raise ValueError("Unknown --from-stage value: {!r}".format(from_stage))
        if from_stage not in selected:
            raise ValueError("--from-stage must be included in --stages")
        selected = selected[STAGE_INDEX[from_stage]:]

    if force_stage is not None:
        if force_stage not in STAGES:
            raise ValueError("Unknown --force-stage value: {!r}".format(force_stage))
        if force_stage not in selected:
            raise ValueError("--force-stage must be included in the selected stages")
        # A forced stage is the only stage re-run in this invocation. Its dependants
        # are reset to pending when its output changes and are planned on the next run.
        selected = [force_stage]

    return selected


def plan_stages(
    company: Any,
    states: Optional[Mapping[str, Mapping[str, Any]]] = None,
    stages: Optional[Sequence[str]] = None,
    from_stage: Optional[str] = None,
    force: bool = False,
    force_stage: Optional[str] = None,
) -> List[str]:
    """Return ordered stages that may execute for this company.

    A missing video does not suppress link from the plan when record is planned:
    link becomes due after record writes its videos row.
    """
    states = states or {}
    selected = effective_stages(stages, from_stage, force_stage)
    forced_only = force_stage is not None

    eligible: Dict[str, bool] = {}

    for stage in STAGES:
        if stage not in selected:
            eligible[stage] = False
            continue

        stage_force = force or stage == force_stage
        state = states.get(stage)
        if not stage_force and is_terminal_state(state):
            eligible[stage] = False
            continue

        if stage in ("enrich", "record") and is_no_website(company):
            eligible[stage] = False
            continue

        if stage == "enrich":
            eligible[stage] = stage_force or is_due(stage, company)
        elif stage == "record":
            eligible[stage] = stage_force or is_due(stage, company)
        elif stage == "link":
            link_gate = stage_force or is_due(stage, company)
            record_will_run = (
                not forced_only
                and "record" in selected
                and eligible.get("record", False)
            )
            eligible[stage] = link_gate or record_will_run

    return [stage for stage in STAGES if eligible.get(stage, False)]


def planned_stage_status(
    stage: str,
    company: Any,
    states: Optional[Mapping[str, Mapping[str, Any]]],
    planned: Iterable[str],
    selected: Sequence[str],
    force: bool = False,
    force_stage: Optional[str] = None,
) -> Tuple[str, str]:
    """Return a dry-run status/reason without mutating state or calling an adapter."""
    states = states or {}
    state = states.get(stage)
    forced = force or stage == force_stage

    if stage not in selected:
        return "not_selected", "not_selected"

    if not forced and is_terminal_state(state):
        return _reported_state(state), "stored_state"

    if stage in ("enrich", "record") and is_no_website(company):
        return "skipped", "no_website"

    if stage in planned:
        if stage == "link" and not has_video(company):
            return "pending", "waiting_for_record"
        return "pending", "would_run"

    if stage == "link" and not has_video(company):
        return "blocked", "missing_video"

    return "skipped", "already_satisfied"


def _reported_state(state: Mapping[str, Any]) -> str:
    status = state.get("status", "pending")
    if status == "skipped" and state_detail(state).get("reason") == "blocked":
        return "blocked"
    return status
