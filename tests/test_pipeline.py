import json
from copy import deepcopy

import pytest

from pipeline import (
    STAGES,
    address_complete,
    effective_stages,
    is_due,
    is_terminal_state,
    plan_stages,
)
from run_pipeline import (
    EnrichAdapter, LinkAdapter, PipelineRunner, RecordAdapter, StageResult,
)


def company(
    company_id=1,
    name="Example GmbH",
    status=0,
    web="https://example.test",
    postcode="10115",
    city="Berlin",
    street="Hauptstrasse",
    house_no="12",
    video_url=None,
    has_video_row=False,
    link_token=None,
):
    return {
        "id": company_id,
        "company_name": name,
        "status": status,
        "web": web,
        "postcode": postcode,
        "city": city,
        "street": street,
        "house_no": house_no,
        "video_url": video_url,
        "has_video_row": has_video_row,
        "link_token": link_token,
    }


class FakeRepository:
    def __init__(self, companies, states=None):
        self.companies = {item["id"]: deepcopy(item) for item in companies}
        self.states = deepcopy(states or {})
        self.run_id = 100
        self.opened_runs = []
        self.closed_runs = []
        self.marks = []

    def open_run(self, total):
        self.opened_runs.append(total)
        self.run_id += 1
        return self.run_id

    def close_run(self, run_id, status, total, summary):
        self.closed_runs.append((run_id, status, total, deepcopy(summary)))

    def mark_state(self, company_id, stage, status, message="", detail=None):
        state = {"status": status, "error": message or None, "detail": deepcopy(detail or {})}
        self.states.setdefault(company_id, {})[stage] = state
        self.marks.append((company_id, stage, status, message, deepcopy(detail or {})))

    def get_company(self, company_id):
        return deepcopy(self.companies[company_id])


class FakeAdapter:
    def __init__(self, stage, repository, results=None, mutate=None):
        self.stage = stage
        self.repository = repository
        self.results = list(results or [StageResult(stage, "done", "ok")])
        self.mutate = mutate
        self.calls = []

    def run(self, company, force=False):
        self.calls.append((company["id"], force))
        result = self.results.pop(0) if len(self.results) > 1 else self.results[0]
        if result.status == "done" and self.mutate:
            self.mutate(self.repository.companies[company["id"]])
        return result


def make_runner(repo, adapters, **kwargs):
    kwargs.setdefault("sleeper", lambda _seconds: None)
    return PipelineRunner(
        repository=repo,
        adapters=adapters,
        base_url="http://localhost:8000",
        **kwargs
    )


def all_adapters(repo, enrich=None, record=None, link=None):
    return {
        "enrich": enrich or FakeAdapter("enrich", repo),
        "record": record or FakeAdapter(
            "record", repo,
            mutate=lambda row: row.update(
                has_video_row=True,
                video_url="http://localhost:8000/media/example.webm",
            ),
        ),
        "link": link or FakeAdapter(
            "link", repo,
            mutate=lambda row: row.update(link_token="opaque-token"),
        ),
    }


def test_address_complete_requires_all_four_non_empty_fields():
    row = company()
    assert address_complete(row)
    row["house_no"] = "  "
    assert not address_complete(row)


def test_stage_gates_match_task_7_definitions():
    row = company(status=0)
    assert not is_due("enrich", row)
    assert is_due("record", row)
    assert not is_due("link", row)

    row.update(status=3, postcode="")
    assert is_due("enrich", row)

    row.update(has_video_row=True, video_url="http://example.test/video.webm")
    assert not is_due("record", row)
    assert is_due("link", row)

    row["link_token"] = "token"
    assert not is_due("link", row)


def test_plan_for_incomplete_company_includes_all_three_ordered_stages():
    row = company(status=3, postcode="")
    assert plan_stages(row) == ["enrich", "record", "link"]


def test_plan_for_complete_company_without_video_runs_record_and_link():
    row = company(status=0)
    assert plan_stages(row) == ["record", "link"]


def test_complete_company_with_video_and_token_is_fully_skipped():
    row = company(
        video_url="http://localhost/media/a.webm",
        has_video_row=True,
        link_token="existing-token",
    )
    assert plan_stages(row) == []


def test_no_website_status_five_cannot_be_enriched_or_recorded():
    row = company(status=5, web="https://still-present.test")
    assert plan_stages(row) == []


def test_done_and_skipped_states_are_terminal_but_blocked_skips_can_resume():
    assert is_terminal_state({"status": "done"})
    assert is_terminal_state({"status": "skipped", "detail": {"reason": "already_satisfied"}})
    assert not is_terminal_state({"status": "failed"})
    assert not is_terminal_state({"status": "running"})
    assert is_terminal_state({"status": "skipped", "detail": {"reason": "blocked"}})


def test_plan_respects_resume_and_retries_failed_stage():
    row = company(status=3, postcode="")
    states = {
        "enrich": {"status": "done", "detail": {}},
        "record": {"status": "skipped", "detail": {"reason": "blocked"}},
        "link": {"status": "failed", "detail": {}},
    }
    # Done/skipped are terminal, including blocked skips. Once the upstream
    # output changes the orchestrator explicitly resets dependants to pending.
    assert plan_stages(row, states) == []

    states["record"] = {"status": "pending", "detail": {"reason": "upstream_output_changed"}}
    assert plan_stages(row, states) == ["record", "link"]

    row.update(has_video_row=True, video_url="http://localhost/media/a.webm")
    states["record"] = {"status": "done", "detail": {}}
    assert plan_stages(row, states) == ["link"]


def test_from_stage_and_force_stage_selection():
    assert effective_stages(from_stage="record") == ["record", "link"]
    assert effective_stages(force_stage="record") == ["record"]
    with pytest.raises(ValueError):
        effective_stages(stages=["record"], from_stage="enrich")


def test_runner_completes_three_stages_and_verifies_report_urls():
    row = company(status=3, postcode="")
    repo = FakeRepository([row])

    def enrich_mutation(target):
        target.update(status=0, postcode="10115")

    adapters = all_adapters(
        repo,
        enrich=FakeAdapter("enrich", repo, mutate=enrich_mutation),
    )
    report = make_runner(repo, adapters).run([row], output_path=None)

    assert report["status"] == "completed"
    assert report["companies"][0]["stages"] == {
        "enrich": "done", "record": "done", "link": "done"
    }
    assert report["companies"][0]["watch_url"] == "http://localhost:8000/watch?id=opaque-token"
    assert repo.closed_runs[0][1] == "completed"
    assert [entry[1] for entry in repo.marks if entry[2] == "running"] == list(STAGES)


def test_rerun_is_idempotent_and_does_not_call_completed_adapters():
    row = company(
        video_url="http://localhost/media/a.webm",
        has_video_row=True,
        link_token="existing-token",
    )
    previous = {
        1: {
            "enrich": {"status": "done", "detail": {}},
            "record": {"status": "done", "detail": {}},
            "link": {"status": "done", "detail": {}},
        }
    }
    repo = FakeRepository([row], previous)
    adapters = all_adapters(repo)
    report = make_runner(repo, adapters).run([row], repo.states)

    assert all(not adapter.calls for adapter in adapters.values())
    assert report["companies"][0]["stages"] == {
        "enrich": "done", "record": "done", "link": "done"
    }
    assert repo.marks == []


def test_failed_enrich_blocks_downstream_but_batch_continues():
    first = company(company_id=1, name="Broken GmbH", status=3, postcode="")
    second = company(company_id=2, name="Good GmbH", status=0)
    repo = FakeRepository([first, second])
    failing_enrich = FakeAdapter(
        "enrich", repo,
        results=[StageResult("enrich", "failed", "API unavailable", {"retryable": False})],
    )
    good_enrich = FakeAdapter("enrich", repo, mutate=lambda row: row.update(status=0, postcode="10115"))
    adapters = all_adapters(repo, enrich=failing_enrich)

    # Per-company behavior is deterministic in this fake adapter: fail first, then succeed.
    class CompanyAwareEnrich:
        calls = []
        def run(self, item, force=False):
            self.calls.append(item["id"])
            if item["id"] == 1:
                return StageResult("enrich", "failed", "API unavailable", {"retryable": False})
            repo.companies[2].update(status=0, postcode="10115")
            return StageResult("enrich", "done", "address complete")

    adapters["enrich"] = CompanyAwareEnrich()
    report = make_runner(repo, adapters).run([first, second])

    by_id = {item["id"]: item for item in report["companies"]}
    assert by_id[1]["stages"]["enrich"] == "failed"
    assert by_id[1]["stages"]["record"] == "blocked"
    assert by_id[1]["stages"]["link"] == "blocked"
    assert by_id[2]["stages"]["record"] == "done"
    assert by_id[2]["stages"]["link"] == "done"
    assert report["summary"]["record"]["blocked"] == 1
    assert report["summary"]["record"]["failed"] == 0


def test_only_transient_enrich_failures_are_retried_with_backoff():
    row = company(status=3, postcode="")
    repo = FakeRepository([row])
    adapter = FakeAdapter(
        "enrich", repo,
        results=[
            StageResult("enrich", "failed", "temporary API error", {"retryable": True}),
            StageResult("enrich", "done", "ok"),
        ],
    )
    delays = []
    runner = make_runner(
        repo, all_adapters(repo, enrich=adapter), retries=1, sleeper=delays.append
    )
    result = runner._run_with_retries("enrich", row)
    assert result.status == "done"
    assert delays == [2]
    assert len(adapter.calls) == 2


def test_dry_run_does_not_write_state_or_call_adapters():
    row = company(status=3, postcode="")
    repo = FakeRepository([row])
    adapters = all_adapters(repo)
    report = make_runner(repo, adapters).run([row], dry_run=True)

    assert report["dry_run"] is True
    assert report["companies"][0]["plan"] == ["enrich", "record", "link"]
    assert report["companies"][0]["stages"] == {
        "enrich": "pending", "record": "pending", "link": "pending"
    }
    assert not repo.opened_runs
    assert not repo.marks
    assert all(not adapter.calls for adapter in adapters.values())


def test_force_stage_runs_only_named_stage_and_resets_dependants_after_output_change():
    row = company(
        video_url="http://localhost/media/old.webm",
        has_video_row=True,
        link_token="existing-token",
    )
    previous = {
        1: {
            "enrich": {"status": "done", "detail": {}},
            "record": {"status": "done", "detail": {}},
            "link": {"status": "done", "detail": {}},
        }
    }
    repo = FakeRepository([row], previous)
    record = FakeAdapter(
        "record", repo,
        mutate=lambda target: target.update(video_url="http://localhost/media/new.webm"),
    )
    adapters = all_adapters(repo, record=record)
    report = make_runner(repo, adapters, force_stage="record").run([row], repo.states)

    assert len(record.calls) == 1 and record.calls[0][1] is True
    assert not adapters["enrich"].calls
    assert not adapters["link"].calls
    assert repo.states[1]["link"]["status"] == "pending"
    assert repo.states[1]["link"]["detail"]["reason"] == "upstream_output_changed"
    assert report["companies"][0]["stages"]["link"] == "pending"


def test_stop_on_first_marks_run_aborted_and_does_not_process_next_company():
    first = company(company_id=1, name="Broken GmbH", status=3, postcode="")
    second = company(company_id=2, name="Not reached GmbH", status=3, postcode="")
    repo = FakeRepository([first, second])
    failing = FakeAdapter(
        "enrich", repo,
        results=[StageResult("enrich", "failed", "permanent error", {"retryable": False})],
    )
    adapters = all_adapters(repo, enrich=failing)
    report = make_runner(repo, adapters, stop_on_first=True).run([first, second])

    assert report["status"] == "aborted"
    assert len(report["companies"]) == 2
    assert report["companies"][1]["detail"] == "not processed after --stop-on-first"
    assert repo.closed_runs[0][1] == "aborted"


def test_report_summary_distinguishes_blocked_from_failed():
    row = company()
    repo = FakeRepository([row])
    report = make_runner(repo, all_adapters(repo)).run([row], dry_run=True)
    assert report["summary"]["link"]["pending"] == 1
    assert report["summary"]["link"]["failed"] == 0


def test_adapters_verify_database_output_even_when_subprocess_exit_code_is_nonzero(monkeypatch):
    import run_pipeline
    from types import SimpleNamespace

    row = company(status=3, postcode="")
    repo = FakeRepository([row])

    def fake_subprocess(command, **_kwargs):
        script = str(command[1])
        target = repo.companies[1]
        if script.endswith("enrich_companies.py"):
            target.update(status=0, postcode="10115", city="Berlin", street="Hauptstrasse", house_no="12")
        elif script.endswith("capture_address_video.py"):
            target.update(has_video_row=True, video_url="http://localhost/media/example.webm")
        elif script.endswith("make_video_links.py"):
            target.update(link_token="db-verified-token")
        return SimpleNamespace(returncode=1)

    monkeypatch.setattr(run_pipeline.subprocess, "run", fake_subprocess)
    enrich_result = EnrichAdapter(repo).run(row)
    assert enrich_result.status == "done"

    enriched = repo.get_company(1)
    record_result = RecordAdapter(repo).run(enriched)
    assert record_result.status == "done"

    recorded = repo.get_company(1)
    link_result = LinkAdapter(repo, "http://localhost:8000").run(recorded)
    assert link_result.status == "done"
    assert link_result.detail["watch_url"].endswith("/watch?id=db-verified-token")


def test_record_adapter_reports_task5_existing_video_as_skipped_on_force(monkeypatch):
    import run_pipeline
    from types import SimpleNamespace

    row = company(video_url="http://localhost/media/existing.webm", has_video_row=True)
    repo = FakeRepository([row])
    monkeypatch.setattr(
        run_pipeline.subprocess, "run",
        lambda *_args, **_kwargs: SimpleNamespace(returncode=0),
    )

    result = RecordAdapter(repo).run(row, force=True)
    assert result.status == "skipped"
    assert result.detail["reason"] == "task5_existing_video"


def test_recovered_enrich_resets_blocked_dependants_to_pending_for_next_run():
    row = company(status=4, postcode="")
    initial_states = {
        1: {
            "enrich": {"status": "failed", "detail": {"retryable": True}},
            "record": {"status": "skipped", "detail": {"reason": "blocked"}},
            "link": {"status": "skipped", "detail": {"reason": "blocked"}},
        }
    }
    repo = FakeRepository([row], initial_states)
    enrich = FakeAdapter(
        "enrich", repo,
        mutate=lambda target: target.update(status=0, postcode="10115", city="Berlin", street="Hauptstrasse", house_no="12"),
    )
    adapters = all_adapters(repo, enrich=enrich)

    first_report = make_runner(repo, adapters).run([row], initial_states)
    assert first_report["companies"][0]["stages"]["record"] == "pending"
    assert first_report["companies"][0]["stages"]["link"] == "pending"
    assert repo.states[1]["record"]["status"] == "pending"
    assert repo.states[1]["link"]["status"] == "pending"
    assert not adapters["record"].calls
    assert not adapters["link"].calls

    refreshed = repo.get_company(1)
    second_report = make_runner(repo, adapters).run([refreshed], repo.states)
    assert second_report["companies"][0]["stages"]["record"] == "done"
    assert second_report["companies"][0]["stages"]["link"] == "done"


def test_workers_parallelize_only_enrich_while_record_and_link_stay_on_main_thread():
    import threading

    rows = [
        company(company_id=1, name="Parallel One GmbH", status=3, postcode=""),
        company(company_id=2, name="Parallel Two GmbH", status=3, postcode=""),
    ]
    repo = FakeRepository(rows)
    main_thread = threading.get_ident()
    enrich_threads = []
    record_threads = []
    link_threads = []
    both_enrich_started = threading.Barrier(2)

    class ParallelEnrich:
        def run(self, item):
            enrich_threads.append(threading.get_ident())
            both_enrich_started.wait(timeout=5)
            repo.companies[item["id"]].update(
                status=0, postcode="10115", city="Berlin",
                street="Hauptstrasse", house_no="12",
            )
            return StageResult("enrich", "done", "ok")

    class MainThreadStage:
        def __init__(self, stage, calls):
            self.stage = stage
            self.calls = calls

        def run(self, item):
            self.calls.append(threading.get_ident())
            if self.stage == "record":
                repo.companies[item["id"]].update(
                    has_video_row=True,
                    video_url="http://localhost/media/{}.webm".format(item["id"]),
                )
            else:
                repo.companies[item["id"]]["link_token"] = "token-{}".format(item["id"])
            return StageResult(self.stage, "done", "ok")

    adapters = {
        "enrich": ParallelEnrich(),
        "record": MainThreadStage("record", record_threads),
        "link": MainThreadStage("link", link_threads),
    }
    report = make_runner(repo, adapters, workers=2).run(rows)

    assert report["status"] == "completed"
    assert len(set(enrich_threads)) == 2
    assert all(thread_id != main_thread for thread_id in enrich_threads)
    assert record_threads == [main_thread, main_thread]
    assert link_threads == [main_thread, main_thread]
