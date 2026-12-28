"""Task 7: enrich -> record -> link orchestration.

The existing Task 3/5/6 scripts remain the source of truth for their respective
operations. This module only sequences them and verifies their DB side effects.
"""

import argparse
import concurrent.futures
import json
import inspect
import os
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple
from urllib.parse import quote, urljoin

from dotenv import load_dotenv

from pipeline import (
    STAGES,
    address_complete,
    effective_stages,
    has_video,
    is_due,
    is_terminal_state,
    plan_stages,
    planned_stage_status,
)

BASE_DIR = Path(__file__).resolve().parent

PIPELINE_DDL = """
CREATE TABLE IF NOT EXISTS pipeline_state (
    id          SERIAL PRIMARY KEY,
    company_id  INTEGER NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
    stage       TEXT NOT NULL CHECK (stage IN ('enrich', 'record', 'link')),
    status      TEXT NOT NULL CHECK (status IN
                ('pending', 'running', 'done', 'skipped', 'failed')),
    started_at  TIMESTAMPTZ,
    finished_at TIMESTAMPTZ,
    error       TEXT,
    detail      JSONB,
    UNIQUE (company_id, stage)
);

CREATE INDEX IF NOT EXISTS idx_pipeline_state_status
    ON pipeline_state(status);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id          SERIAL PRIMARY KEY,
    started_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    finished_at TIMESTAMPTZ,
    status      TEXT CHECK (status IN ('running', 'completed', 'aborted')),
    total       INTEGER,
    summary     JSONB
);
"""


@dataclass
class StageResult:
    stage: str
    status: str  # done | skipped | failed
    message: str = ""
    detail: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.stage not in STAGES:
            raise ValueError("Invalid stage: {}".format(self.stage))
        if self.status not in ("done", "skipped", "failed"):
            raise ValueError("Invalid result status: {}".format(self.status))


class PostgresRepository:
    """Small repository; each operation owns its connection (thread-safe)."""

    def connect(self):
        required = ("DB_HOST", "DB_PORT", "DB_NAME", "DB_USER", "DB_PASSWORD")
        missing = [name for name in required if not os.environ.get(name)]
        if missing:
            raise RuntimeError(
                "Missing database environment variables: " + ", ".join(missing)
            )

        try:
            import psycopg2
        except ImportError as error:
            raise RuntimeError(
                "psycopg2 is not installed. Run: pip install -r requirements.txt"
            ) from error

        return psycopg2.connect(
            host=os.environ["DB_HOST"],
            port=int(os.environ["DB_PORT"]),
            dbname=os.environ["DB_NAME"],
            user=os.environ["DB_USER"],
            password=os.environ["DB_PASSWORD"],
            connect_timeout=5,
        )

    def ensure_schema(self) -> None:
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute(PIPELINE_DDL)
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def pipeline_state_exists(self) -> bool:
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute("SELECT to_regclass('public.pipeline_state')")
                return cursor.fetchone()[0] is not None
        finally:
            connection.close()

    def _fetch_companies(self, company_name: Optional[str], limit: Optional[int]) -> List[dict]:
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                query = """
                    SELECT c.id, c.company_name, c.status,
                           c.postcode, c.city, c.street, c.house_no,
                           c.web, c.link_token,
                           (v.company_name IS NOT NULL) AS has_video_row,
                           v.video_url
                    FROM companies c
                    LEFT JOIN videos v ON v.company_name = c.company_name
                """
                conditions = []
                params: List[Any] = []
                if company_name:
                    conditions.append("c.company_name = %s")
                    params.append(company_name)
                if conditions:
                    query += " WHERE " + " AND ".join(conditions)
                query += " ORDER BY c.id"
                if limit is not None:
                    query += " LIMIT %s"
                    params.append(limit)

                cursor.execute(query, params)
                names = [column[0] for column in cursor.description]
                return [dict(zip(names, row)) for row in cursor.fetchall()]
        finally:
            connection.close()

    def load_snapshot(
        self, company_name: Optional[str] = None, limit: Optional[int] = None,
        allow_missing_state_table: bool = False,
    ) -> Tuple[List[dict], Dict[int, Dict[str, dict]]]:
        companies = self._fetch_companies(company_name, limit)
        states: Dict[int, Dict[str, dict]] = {}
        if not companies:
            return companies, states

        if allow_missing_state_table and not self.pipeline_state_exists():
            return companies, states

        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                if not allow_missing_state_table:
                    cursor.executemany(
                        """
                        INSERT INTO pipeline_state (company_id, stage, status, detail)
                        VALUES (%s, %s, 'pending', '{}'::jsonb)
                        ON CONFLICT (company_id, stage) DO NOTHING
                        """,
                        [
                            (company["id"], stage)
                            for company in companies
                            for stage in STAGES
                        ],
                    )
                    connection.commit()
                cursor.execute(
                    """
                    SELECT company_id, stage, status, error, detail
                    FROM pipeline_state
                    WHERE company_id = ANY(%s)
                    """,
                    ([company["id"] for company in companies],),
                )
                for company_id, stage, status, error, detail in cursor.fetchall():
                    states.setdefault(company_id, {})[stage] = {
                        "status": status,
                        "error": error,
                        "detail": detail or {},
                    }
            return companies, states
        finally:
            connection.close()

    def get_company(self, company_id: int) -> dict:
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    SELECT c.id, c.company_name, c.status,
                           c.postcode, c.city, c.street, c.house_no,
                           c.web, c.link_token,
                           (v.company_name IS NOT NULL) AS has_video_row,
                           v.video_url
                    FROM companies c
                    LEFT JOIN videos v ON v.company_name = c.company_name
                    WHERE c.id = %s
                    """,
                    (company_id,),
                )
                row = cursor.fetchone()
                if row is None:
                    raise LookupError("Company id={} no longer exists".format(company_id))
                return dict(zip([column[0] for column in cursor.description], row))
        finally:
            connection.close()

    def mark_state(
        self, company_id: int, stage: str, status: str,
        message: str = "", detail: Optional[dict] = None,
    ) -> None:
        detail = dict(detail or {})
        if message and "message" not in detail:
            detail["message"] = message
        error_text = message if status == "failed" else None
        terminal = status in ("done", "skipped", "failed")
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO pipeline_state
                        (company_id, stage, status, started_at, finished_at, error, detail)
                    VALUES (
                        %s, %s, %s,
                        CASE WHEN %s = 'running' THEN NOW() ELSE NULL END,
                        CASE WHEN %s THEN NOW() ELSE NULL END,
                        %s, %s::jsonb
                    )
                    ON CONFLICT (company_id, stage) DO UPDATE SET
                        status = EXCLUDED.status,
                        started_at = CASE
                            WHEN EXCLUDED.status = 'running' THEN NOW()
                            WHEN EXCLUDED.status = 'pending' THEN NULL
                            ELSE pipeline_state.started_at
                        END,
                        finished_at = CASE
                            WHEN EXCLUDED.status IN ('done', 'skipped', 'failed') THEN NOW()
                            WHEN EXCLUDED.status IN ('running', 'pending') THEN NULL
                            ELSE pipeline_state.finished_at
                        END,
                        error = EXCLUDED.error,
                        detail = EXCLUDED.detail
                    """,
                    (
                        company_id, stage, status, status, terminal,
                        error_text, json.dumps(detail, ensure_ascii=False),
                    ),
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def open_run(self, total: int) -> int:
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    "INSERT INTO pipeline_runs (status, total) VALUES ('running', %s) RETURNING id",
                    (total,),
                )
                run_id = cursor.fetchone()[0]
            connection.commit()
            return run_id
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def close_run(self, run_id: int, status: str, total: int, summary: dict) -> None:
        connection = self.connect()
        try:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    UPDATE pipeline_runs
                    SET status = %s, total = %s, finished_at = NOW(), summary = %s::jsonb
                    WHERE id = %s
                    """,
                    (status, total, json.dumps(summary, ensure_ascii=False), run_id),
                )
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()


class EnrichAdapter:
    def __init__(self, repository: PostgresRepository):
        self.repository = repository

    def run(self, company: Mapping[str, Any], force: bool = False) -> StageResult:
        command = [sys.executable, str(BASE_DIR / "enrich_companies.py"), "--company", company["company_name"]]
        process_error = None
        return_code = None
        try:
            completed = subprocess.run(command, cwd=str(BASE_DIR), check=False)
            return_code = completed.returncode
        except Exception as error:  # subprocess launch errors are ordinary stage failures
            process_error = str(error)

        try:
            current = self.repository.get_company(company["id"])
        except Exception as error:
            return StageResult(
                "enrich", "failed", "could not verify enrichment in PostgreSQL: {}".format(error),
                {"retryable": False, "return_code": return_code},
            )

        if address_complete(current):
            return StageResult(
                "enrich", "done", "address complete (verified in PostgreSQL)",
                {"return_code": return_code, "process_error": process_error},
            )

        status = current.get("status")
        try:
            retryable = status is not None and int(status) == 4
        except (TypeError, ValueError):
            retryable = False

        message = "transport/API error (status=4)" if retryable else "address incomplete (status={!r})".format(status)
        if process_error:
            message += "; subprocess: " + process_error
        elif return_code not in (None, 0):
            message += "; subprocess exit code {}".format(return_code)

        return StageResult(
            "enrich", "failed", message,
            {"retryable": retryable, "company_status": status, "return_code": return_code},
        )


class RecordAdapter:
    def __init__(self, repository: PostgresRepository):
        self.repository = repository

    def run(self, company: Mapping[str, Any], force: bool = False) -> StageResult:
        command = [sys.executable, str(BASE_DIR / "capture_address_video.py"), "--company", company["company_name"]]
        previous_video_url = str(company.get("video_url") or "").strip()
        process_error = None
        return_code = None
        try:
            completed = subprocess.run(command, cwd=str(BASE_DIR), check=False)
            return_code = completed.returncode
        except Exception as error:
            process_error = str(error)

        try:
            current = self.repository.get_company(company["id"])
        except Exception as error:
            return StageResult(
                "record", "failed", "could not verify uploaded video in PostgreSQL: {}".format(error),
                {"retryable": False, "return_code": return_code},
            )

        video_url = str(current.get("video_url") or "").strip()
        if video_url:
            if force and previous_video_url and video_url == previous_video_url:
                return StageResult(
                    "record", "skipped",
                    "Task 5 found an existing video and does not overwrite it; recording was unchanged",
                    {"reason": "task5_existing_video", "video_url": video_url, "return_code": return_code},
                )
            return StageResult(
                "record", "done", "uploaded video verified in PostgreSQL",
                {"video_url": video_url, "return_code": return_code, "process_error": process_error},
            )

        message = "videos row with a non-empty video_url was not created"
        if process_error:
            message += "; subprocess: " + process_error
        elif return_code not in (None, 0):
            message += "; subprocess exit code {}".format(return_code)
        return StageResult(
            "record", "failed", message,
            {"retryable": False, "return_code": return_code, "process_error": process_error},
        )


class LinkAdapter:
    def __init__(self, repository: PostgresRepository, base_url: str):
        self.repository = repository
        self.base_url = base_url

    def run(self, company: Mapping[str, Any], force: bool = False) -> StageResult:
        command = [
            sys.executable, str(BASE_DIR / "make_video_links.py"),
            "--company", company["company_name"],
            "--base-url", self.base_url,
        ]
        if force:
            command.append("--force")

        process_error = None
        return_code = None
        try:
            completed = subprocess.run(command, cwd=str(BASE_DIR), check=False)
            return_code = completed.returncode
        except Exception as error:
            process_error = str(error)

        try:
            current = self.repository.get_company(company["id"])
        except Exception as error:
            return StageResult(
                "link", "failed", "could not verify link token in PostgreSQL: {}".format(error),
                {"retryable": False, "return_code": return_code},
            )

        token = str(current.get("link_token") or "").strip()
        if token:
            watch_url = urljoin(self.base_url.rstrip("/") + "/", "watch") + "?id=" + quote(token, safe="")
            return StageResult(
                "link", "done", "shareable watch link verified in PostgreSQL",
                {"watch_url": watch_url, "return_code": return_code, "process_error": process_error},
            )

        message = "link_token was not created"
        if process_error:
            message += "; subprocess: " + process_error
        elif return_code not in (None, 0):
            message += "; subprocess exit code {}".format(return_code)
        return StageResult(
            "link", "failed", message,
            {"retryable": False, "return_code": return_code, "process_error": process_error},
        )


class PipelineRunner:
    def __init__(
        self,
        repository: Any,
        adapters: Mapping[str, Any],
        base_url: str,
        stages: Optional[Sequence[str]] = None,
        from_stage: Optional[str] = None,
        force: bool = False,
        force_stage: Optional[str] = None,
        retries: int = 1,
        workers: int = 1,
        stop_on_first: bool = False,
        sleeper=time.sleep,
    ):
        if retries < 0:
            raise ValueError("retries must be >= 0")
        if workers < 1:
            raise ValueError("workers must be >= 1")
        self.repository = repository
        self.adapters = adapters
        self.base_url = base_url
        self.force = force
        self.force_stage = force_stage
        self.stages = effective_stages(stages, from_stage, force_stage)
        self.retries = retries
        self.workers = workers
        self.stop_on_first = stop_on_first
        self.sleeper = sleeper

    def _forced(self, stage: str) -> bool:
        return self.force or stage == self.force_stage

    def _selected(self, stage: str) -> bool:
        return stage in self.stages

    def _should_attempt(self, stage: str, company: Mapping[str, Any], states: Mapping[str, dict]) -> bool:
        if not self._selected(stage):
            return False
        if not self._forced(stage) and is_terminal_state(states.get(stage)):
            return False
        if stage in ("enrich", "record"):
            status = company.get("status")
            try:
                if status is not None and int(status) == 5:
                    return False
            except (TypeError, ValueError):
                pass
            if not str(company.get("web") or "").strip():
                return False
        return self._forced(stage) or is_due(stage, company)

    def _run_with_retries(self, stage: str, company: Mapping[str, Any]) -> StageResult:
        adapter = self.adapters[stage]
        last_result = None
        for attempt in range(self.retries + 1):
            try:
                run_parameters = inspect.signature(adapter.run).parameters.values()
                accepts_force = any(
                    parameter.name == "force" or parameter.kind == inspect.Parameter.VAR_KEYWORD
                    for parameter in run_parameters
                )
                if accepts_force:
                    result = adapter.run(company, force=self._forced(stage))
                else:
                    result = adapter.run(company)
                if not isinstance(result, StageResult):
                    raise TypeError("adapter must return StageResult")
            except Exception as error:
                result = StageResult(stage, "failed", str(error), {"retryable": False})

            last_result = result
            retryable = bool(result.detail.get("retryable"))
            if result.status != "failed" or not retryable or attempt >= self.retries:
                return result

            delay = 2 ** (attempt + 1)
            print("{} | {} | retry {}/{} in {}s".format(
                company["company_name"], stage, attempt + 1, self.retries, delay
            ))
            self.sleeper(delay)

        return last_result

    def _mark(self, company_id: int, stage: str, status: str, message: str = "", detail: Optional[dict] = None) -> dict:
        detail = dict(detail or {})
        if message and "message" not in detail:
            detail["message"] = message
        self.repository.mark_state(company_id, stage, status, message, detail)
        return {
            "status": status,
            "error": message if status == "failed" else None,
            "detail": detail,
        }

    def _existing_or_not_selected(self, stage: str, states: Mapping[str, dict]) -> str:
        if not self._selected(stage):
            state = states.get(stage)
            return _report_state(state) if state else "not_selected"
        state = states.get(stage)
        if state and is_terminal_state(state) and not self._forced(stage):
            return _report_state(state)
        return "pending"

    def _block(
        self, company_id: int, stages: Iterable[str], states: Dict[str, dict],
        reason: str, company_name: Optional[str] = None,
    ) -> None:
        for stage in stages:
            if not self._selected(stage):
                continue
            state = states.get(stage)
            if not self._forced(stage) and is_terminal_state(state):
                continue
            states[stage] = self._mark(
                company_id, stage, "skipped", reason,
                {"reason": "blocked", "blocked_by": reason},
            )
            print("{} | {} | blocked".format(company_name or company_id, stage))

    def _skip(self, company_id: int, stage: str, states: Dict[str, dict], reason: str, message: str) -> str:
        if not self._forced(stage) and is_terminal_state(states.get(stage)):
            return _report_state(states[stage])
        states[stage] = self._mark(
            company_id, stage, "skipped", message,
            {"reason": reason},
        )
        return "skipped"

    def _schedule_enrich(
        self, companies: Sequence[dict], states_by_company: Mapping[int, Dict[str, dict]],
        executor: Optional[concurrent.futures.ThreadPoolExecutor],
    ) -> Dict[int, concurrent.futures.Future]:
        futures: Dict[int, concurrent.futures.Future] = {}
        if executor is None or "enrich" not in self.stages:
            return futures
        for company in companies:
            company_id = company["id"]
            states = states_by_company.get(company_id, {})
            if self._should_attempt("enrich", company, states):
                self._mark(company_id, "enrich", "running", "enrichment started", {})
                futures[company_id] = executor.submit(self._run_with_retries, "enrich", dict(company))
        return futures

    def run(
        self,
        companies: Sequence[dict],
        states_by_company: Optional[Mapping[int, Dict[str, dict]]] = None,
        dry_run: bool = False,
        output_path: Optional[Path] = None,
    ) -> dict:
        states_by_company = {
            company_id: {stage: dict(state) for stage, state in stage_states.items()}
            for company_id, stage_states in (states_by_company or {}).items()
        }
        if dry_run:
            report = self._dry_run_report(companies, states_by_company)
            if output_path:
                write_report(output_path, report)
            return report

        run_id = self.repository.open_run(len(companies))
        report_companies: List[dict] = []
        abort = False
        executor = None
        futures: Dict[int, concurrent.futures.Future] = {}
        # Enrich is the only parallel stage. Keep it serial when stop-on-first is
        # enabled so no later company's API call is queued before the first result.
        try:
            if "enrich" in self.stages and not self.stop_on_first:
                executor = concurrent.futures.ThreadPoolExecutor(max_workers=self.workers)
                futures = self._schedule_enrich(companies, states_by_company, executor)

            for company in companies:
                company_id = company["id"]
                name = company["company_name"]
                states = states_by_company.setdefault(company_id, {})
                current = dict(company)
                executed = set()
                errors: List[str] = []
                address_before = _enrich_signature(current)
                enrich_failed = False
                record_failed = False
                changed_outputs: List[str] = []

                # ----- ENRICH -----
                if self._selected("enrich"):
                    if self._should_attempt("enrich", current, states):
                        print("{} | enrich | running".format(name))
                        if company_id in futures:
                            result = futures[company_id].result()
                        else:
                            self._mark(company_id, "enrich", "running", "enrichment started", {})
                            result = self._run_with_retries("enrich", current)
                        states["enrich"] = self._mark(
                            company_id, "enrich", result.status, result.message, result.detail
                        )
                        executed.add("enrich")
                        print("{} | enrich | {}".format(name, result.status))
                        if result.status == "failed":
                            errors.append("enrich: " + result.message)
                            enrich_failed = True
                        current = self.repository.get_company(company_id)
                        if _enrich_signature(current) != address_before:
                            changed_outputs.append("enrich")
                    elif self._status_is_no_website(current):
                        self._skip(company_id, "enrich", states, "no_website", "company has no website")
                        print("{} | enrich | skipped".format(name))
                    elif not is_due("enrich", current):
                        self._skip(company_id, "enrich", states, "already_satisfied", "address is complete")
                        print("{} | enrich | skipped".format(name))
                    else:
                        print("{} | enrich | {}".format(name, self._existing_or_not_selected("enrich", states)))
                else:
                    print("{} | enrich | {}".format(name, self._existing_or_not_selected("enrich", states)))

                # A failed selected enrich blocks the downstream steps for this
                # company, without counting those blocked stages as failures.
                if enrich_failed:
                    self._block(company_id, ("record", "link"), states, "enrich_failed", name)
                    report_companies.append(self._company_report(current, states, errors))
                    if self.stop_on_first:
                        abort = True
                        break
                    continue

                # ----- RECORD -----
                current = self.repository.get_company(company_id)
                if self._selected("record"):
                    if self._should_attempt("record", current, states):
                        print("{} | record | running".format(name))
                        self._mark(company_id, "record", "running", "video recording started", {})
                        result = self._run_with_retries("record", current)
                        states["record"] = self._mark(
                            company_id, "record", result.status, result.message, result.detail
                        )
                        executed.add("record")
                        print("{} | record | {}".format(name, result.status))
                        after_record = self.repository.get_company(company_id)
                        if str(after_record.get("video_url") or "") != str(current.get("video_url") or ""):
                            changed_outputs.append("record")
                        current = after_record
                        if result.status == "failed":
                            errors.append("record: " + result.message)
                            record_failed = True
                    elif self._status_is_no_website(current):
                        self._skip(company_id, "record", states, "no_website", "company has no website")
                        print("{} | record | skipped".format(name))
                    elif not is_due("record", current):
                        self._skip(company_id, "record", states, "already_satisfied", "uploaded video already exists")
                        print("{} | record | skipped".format(name))
                    else:
                        print("{} | record | {}".format(name, self._existing_or_not_selected("record", states)))
                else:
                    print("{} | record | {}".format(name, self._existing_or_not_selected("record", states)))

                if record_failed:
                    self._block(company_id, ("link",), states, "record_failed", name)
                else:
                    # ----- LINK -----
                    current = self.repository.get_company(company_id)
                    if self._selected("link"):
                        if self._should_attempt("link", current, states):
                            print("{} | link | running".format(name))
                            self._mark(company_id, "link", "running", "link generation started", {})
                            result = self._run_with_retries("link", current)
                            states["link"] = self._mark(
                                company_id, "link", result.status, result.message, result.detail
                            )
                            executed.add("link")
                            print("{} | link | {}".format(name, result.status))
                            current = self.repository.get_company(company_id)
                            if result.status == "failed":
                                errors.append("link: " + result.message)
                        elif not has_video(current):
                            self._skip(company_id, "link", states, "blocked", "record stage has not produced a video")
                            print("{} | link | blocked".format(name))
                        elif not str(current.get("link_token") or "").strip():
                            # No video token and no eligible record attempt (for
                            # example --stages link): this is a missing prerequisite.
                            self._skip(company_id, "link", states, "blocked", "record stage has not produced a video")
                            print("{} | link | blocked".format(name))
                        else:
                            self._skip(company_id, "link", states, "already_satisfied", "link token already exists")
                            print("{} | link | skipped".format(name))
                    else:
                        print("{} | link | {}".format(name, self._existing_or_not_selected("link", states)))

                # A forced stage is the only stage executed in this invocation.
                # If its output changed, leave dependent terminal states pending
                # so the next run can plan them against the new DB snapshot.
                if "enrich" in changed_outputs:
                    self._reset_dependants(company_id, ("record", "link"), states, executed)
                elif "record" in changed_outputs:
                    self._reset_dependants(company_id, ("link",), states, executed)

                current = self.repository.get_company(company_id)
                report_companies.append(self._company_report(current, states, errors))
                if self.stop_on_first and errors:
                    abort = True
                    break

            # Companies not reached because --stop-on-first aborted the run remain
            # in the report as not processed; no state rows are modified for them.
            if abort:
                processed_ids = {item["id"] for item in report_companies}
                for company in companies:
                    if company["id"] not in processed_ids:
                        report_companies.append(self._company_report(
                            company, states_by_company.get(company["id"], {}), [],
                            unprocessed=True,
                        ))

            report_companies.sort(key=lambda item: item["id"])
            status = "aborted" if abort else "completed"
            summary = build_summary(report_companies)
            report = {
                "run_id": run_id,
                "status": status,
                "dry_run": False,
                "total": len(companies),
                "summary": summary,
                "companies": report_companies,
            }
            self.repository.close_run(run_id, status, len(companies), summary)
            if output_path:
                write_report(output_path, report)
            return report
        except KeyboardInterrupt:
            status = "aborted"
            summary = build_summary(report_companies)
            report = {
                "run_id": run_id,
                "status": status,
                "dry_run": False,
                "total": len(companies),
                "summary": summary,
                "companies": report_companies,
            }
            self.repository.close_run(run_id, status, len(companies), summary)
            if output_path:
                write_report(output_path, report)
            print("Pipeline interrupted; completed stages were saved for resume.", file=sys.stderr)
            return report
        except Exception as error:
            status = "aborted"
            summary = build_summary(report_companies)
            report = {
                "run_id": run_id,
                "status": status,
                "dry_run": False,
                "total": len(companies),
                "summary": summary,
                "companies": report_companies,
                "error": str(error),
            }
            try:
                self.repository.close_run(run_id, status, len(companies), summary)
            finally:
                if output_path:
                    write_report(output_path, report)
            raise
        finally:
            if executor is not None:
                executor.shutdown(wait=True, cancel_futures=True)

    def _status_is_no_website(self, company: Mapping[str, Any]) -> bool:
        status = company.get("status")
        try:
            if status is not None and int(status) == 5:
                return True
        except (TypeError, ValueError):
            pass
        return not bool(str(company.get("web") or "").strip())

    def _reset_dependants(
        self, company_id: int, dependants: Iterable[str], states: Dict[str, dict], executed: set
    ) -> None:
        for stage in dependants:
            if stage in executed:
                continue
            state = states.get(stage)
            if state and state.get("status") in ("done", "skipped", "failed"):
                states[stage] = self._mark(
                    company_id, stage, "pending", "upstream output changed; re-plan on next run",
                    {"reason": "upstream_output_changed"},
                )

    def _company_report(
        self, company: Mapping[str, Any], states: Mapping[str, dict], errors: List[str],
        unprocessed: bool = False,
    ) -> dict:
        stage_statuses = {}
        stage_details = {}
        for stage in STAGES:
            state = states.get(stage)
            if unprocessed:
                status = _report_state(state) if state else "pending"
            elif stage not in self.stages:
                status = _report_state(state) if state else "not_selected"
            elif state:
                status = _report_state(state)
            else:
                status = "pending"
            stage_statuses[stage] = status
            if state and state.get("detail"):
                stage_details[stage] = state.get("detail")

        token = str(company.get("link_token") or "").strip()
        watch_url = None
        if token:
            watch_url = urljoin(self.base_url.rstrip("/") + "/", "watch") + "?id=" + quote(token, safe="")

        item = {
            "id": company["id"],
            "company_name": company["company_name"],
            "stages": stage_statuses,
            "video_url": company.get("video_url") or None,
            "watch_url": watch_url,
        }
        if stage_details:
            item["stage_details"] = stage_details
        if errors:
            item["error"] = "; ".join(errors)
        if unprocessed:
            item["detail"] = "not processed after --stop-on-first"
        return item

    def _dry_run_report(
        self, companies: Sequence[dict], states_by_company: Mapping[int, Dict[str, dict]]
    ) -> dict:
        report_companies = []
        for company in companies:
            states = states_by_company.get(company["id"], {})
            plan = plan_stages(
                company, states, stages=self.stages, force=self.force,
                force_stage=self.force_stage,
            )
            stages_status = {}
            reasons = {}
            for stage in STAGES:
                status, reason = planned_stage_status(
                    stage, company, states, plan, self.stages,
                    force=self.force, force_stage=self.force_stage,
                )
                stages_status[stage] = status
                if reason:
                    reasons[stage] = reason
                print("{} | {} | {}".format(company["company_name"], stage, status))

            token = str(company.get("link_token") or "").strip()
            watch_url = None
            if token:
                watch_url = urljoin(self.base_url.rstrip("/") + "/", "watch") + "?id=" + quote(token, safe="")
            item = {
                "id": company["id"],
                "company_name": company["company_name"],
                "stages": stages_status,
                "plan": plan,
                "video_url": company.get("video_url") or None,
                "watch_url": watch_url,
                "stage_reasons": reasons,
            }
            report_companies.append(item)

        summary = build_summary(report_companies)
        return {
            "run_id": None,
            "status": "dry_run",
            "dry_run": True,
            "total": len(companies),
            "summary": summary,
            "companies": report_companies,
        }


def _enrich_signature(company: Mapping[str, Any]) -> Tuple[str, str, str, str, str]:
    return (str(company.get("status") or ""),) + tuple(
        str(company.get(key) or "").strip()
        for key in ("postcode", "city", "street", "house_no")
    )


def _report_state(state: Optional[Mapping[str, Any]]) -> str:
    if not state:
        return "pending"
    status = state.get("status", "pending")
    detail = state.get("detail") or {}
    if isinstance(detail, str):
        try:
            detail = json.loads(detail)
        except (TypeError, ValueError):
            detail = {}
    if status == "skipped" and isinstance(detail, dict) and detail.get("reason") == "blocked":
        return "blocked"
    return status


def build_summary(companies: Sequence[Mapping[str, Any]]) -> dict:
    summary = {
        stage: {"done": 0, "skipped": 0, "failed": 0, "blocked": 0, "pending": 0, "running": 0}
        for stage in STAGES
    }
    for company in companies:
        for stage in STAGES:
            status = company.get("stages", {}).get(stage, "not_selected")
            if status in summary[stage]:
                summary[stage][status] += 1
    return summary


def write_report(path: Path, report: Mapping[str, Any]) -> None:
    path = Path(path).expanduser()
    if not path.is_absolute():
        path = (BASE_DIR / path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", suffix=".tmp", dir=str(path.parent), delete=False
        ) as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
            file.write("\n")
            temporary_path = Path(file.name)
        temporary_path.replace(path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()


def _env_bool(name: str, default: bool = False) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in ("1", "true", "yes", "on")


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    pre_parser = argparse.ArgumentParser(add_help=False)
    pre_parser.add_argument("--env-file", default=str(BASE_DIR / ".env"))
    pre_args, _ = pre_parser.parse_known_args(argv)
    load_dotenv(pre_args.env_file, override=False)

    parser = argparse.ArgumentParser(
        description="Run the company pipeline: enrich -> record -> link"
    )
    parser.add_argument("--company", help="Process one exact company_name")
    parser.add_argument("--limit", type=int, help="Maximum number of companies")
    parser.add_argument(
        "--stages", default=os.getenv("PIPELINE_STAGES", "enrich,record,link"),
        help="Comma-separated stages (default: enrich,record,link)",
    )
    parser.add_argument("--from-stage", choices=STAGES)
    parser.add_argument("--force", dest="force", action="store_true", default=_env_bool("PIPELINE_FORCE"))
    parser.add_argument("--no-force", dest="force", action="store_false")
    parser.add_argument("--force-stage", choices=STAGES)
    parser.add_argument(
        "--retries", type=int, default=int(os.getenv("PIPELINE_RETRIES", "1")),
        help="Additional retries for transient enrich failures (default: 1)",
    )
    parser.add_argument(
        "--workers", type=int, default=int(os.getenv("PIPELINE_WORKERS", "1")),
        help="Parallel enrich workers; record and link always stay serial",
    )
    parser.add_argument(
        "--stop-on-first", dest="stop_on_first", action="store_true",
        default=_env_bool("PIPELINE_STOP_ON_FIRST"),
    )
    parser.add_argument("--no-stop-on-first", dest="stop_on_first", action="store_false")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument(
        "--output", default=os.getenv("PIPELINE_OUTPUT", "pipeline_report.json"),
        help="JSON report path (default: pipeline_report.json)",
    )
    parser.add_argument("--env-file", default=pre_args.env_file)
    args = parser.parse_args(argv)

    try:
        args.stages = [stage.strip() for stage in args.stages.split(",") if stage.strip()]
        if not args.stages:
            parser.error("--stages must contain at least one stage")
        effective_stages(args.stages, args.from_stage, args.force_stage)
    except ValueError as error:
        parser.error(str(error))

    if args.limit is not None and args.limit < 1:
        parser.error("--limit must be >= 1")
    if args.force and args.force_stage:
        parser.error("--force and --force-stage cannot be used together")
    if args.retries < 0:
        parser.error("--retries must be >= 0")
    if args.workers < 1:
        parser.error("--workers must be >= 1")
    return args


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = parse_args(argv)
    repository = PostgresRepository()

    try:
        if not args.dry_run:
            repository.ensure_schema()
        companies, states = repository.load_snapshot(
            company_name=args.company,
            limit=args.limit,
            allow_missing_state_table=args.dry_run,
        )
        print("Companies selected: {}".format(len(companies)))
        base_url = os.getenv("VIDEO_BASE_URL", "http://localhost:8000")
        runner = PipelineRunner(
            repository=repository,
            adapters={
                "enrich": EnrichAdapter(repository),
                "record": RecordAdapter(repository),
                "link": LinkAdapter(repository, base_url),
            },
            base_url=base_url,
            stages=args.stages,
            from_stage=args.from_stage,
            force=args.force,
            force_stage=args.force_stage,
            retries=args.retries,
            workers=args.workers,
            stop_on_first=args.stop_on_first,
        )
        report = runner.run(
            companies, states, dry_run=args.dry_run, output_path=Path(args.output)
        )
        print("\nPipeline status: {}".format(report["status"]))
        print(json.dumps(report["summary"], ensure_ascii=False, indent=2))
        print("Report written to: {}".format(Path(args.output)))
        return 0 if report["status"] in ("completed", "dry_run") else 1
    except Exception as error:
        print("Pipeline error: {}".format(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
