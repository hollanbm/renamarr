import time
from collections import Counter
from collections.abc import Iterable, Sequence
from enum import StrEnum
from pathlib import PurePosixPath, PureWindowsPath
from typing import Literal, NoReturn

from opentelemetry.trace import NoOpTracer, Span, Tracer
from structlog.contextvars import bound_contextvars
from structlog.stdlib import get_logger

from renamarr.exceptions import ArrOperationError
from renamarr.models.command import CommandPollingSettings
from renamarr.models.media import FileRenameCandidate, FolderRenameBatch, MediaItem
from renamarr.models.scan import ScanFailure, ScanPhase, ScanResult, WorkSummary
from renamarr.protocols import ArrAdapter
from renamarr.telemetry.metrics import NOOP_METRICS, ScanMetrics
from renamarr.telemetry.tracing import (
    batch_context,
    command_span,
    item_span,
    mark_exception,
    phase_span,
    set_outcome,
)

logger = get_logger("renamarr.scan")

_DEFAULT_COMMAND_POLLING = CommandPollingSettings()
_NOOP_TRACER = NoOpTracer()


class _WorkOutcome(StrEnum):
    SUCCEEDED = "success"
    FAILED = "failed"
    SKIPPED = "skipped"


def _log_preview(
    event: str,
    existing_path: str | None,
    new_path: str | None,
    **metadata: int,
) -> None:
    # Arr paths can use either separator, regardless of the container OS.
    logger.info(
        event,
        from_name=PureWindowsPath(existing_path).name if existing_path else "unknown",
        to_name=PureWindowsPath(new_path).name if new_path else "unknown",
        **metadata,
    )
    logger.debug(
        "Rename preview paths",
        existing_path=existing_path,
        new_path=new_path,
        **metadata,
    )


class Renamarr:
    """Run the shared rename workflow through an Arr adapter."""

    def __init__(
        self,
        name: str,
        adapter: ArrAdapter,
        analyze_files: bool = False,
        rename_folders: bool = False,
        command_polling: CommandPollingSettings = _DEFAULT_COMMAND_POLLING,
        *,
        dry_run: bool = False,
        tracer: Tracer = _NOOP_TRACER,
        metrics: ScanMetrics = NOOP_METRICS,
        full_trace: bool = False,
        disabled_instrumentations: frozenset[str] = frozenset(),
    ) -> None:
        self.name = name
        self.adapter = adapter
        self.dry_run = dry_run
        self.analyze_files = analyze_files
        self.rename_folders = rename_folders
        self.command_polling = command_polling
        self._tracer = tracer
        self._metrics = metrics
        self._item_tracer = (
            tracer
            if full_trace and "renamarr_items" not in disabled_instrumentations
            else _NOOP_TRACER
        )
        self._polling_tracer = (
            _NOOP_TRACER if "renamarr_polling" in disabled_instrumentations else tracer
        )

    def scan(self) -> ScanResult:
        """Run a scan and return its structured outcome."""
        with bound_contextvars(instance=self.name, dry_run=self.dry_run):
            if self.dry_run:
                logger.info("Dry run enabled. No files or folders will be changed.")
            else:
                logger.info("Starting Renamarr")
            failures: list[ScanFailure] = []
            with phase_span(self._tracer, ScanPhase.ANALYSIS, self._metrics) as phase:
                analysis_outcome, analysis_error = self._analyze_media()
                phase.finish(analysis_outcome.value)

            try:
                with phase_span(
                    self._tracer, ScanPhase.DISCOVERY, self._metrics
                ) as phase:
                    items = sorted(
                        self.adapter.list_media_items(), key=lambda item: item.title
                    )
                    phase.record_discovery(len(items))
                    if not items:
                        raise ArrOperationError("Media library is empty")
            except ArrOperationError as error:
                analysis = self._summarize_analysis(
                    analysis_outcome, analysis_error, (), failures
                )
                self._record_failure(failures, ScanPhase.DISCOVERY, (), error)
                return self._finish_scan(
                    0, analysis, WorkSummary(), WorkSummary(), failures
                )

            analysis = self._summarize_analysis(
                analysis_outcome, analysis_error, items, failures
            )
            with phase_span(
                self._tracer, ScanPhase.FILE_RENAMES, self._metrics
            ) as phase:
                file_renames = self._rename_files(items, failures)
                phase.record_work(file_renames)
            with phase_span(
                self._tracer, ScanPhase.FOLDER_RENAMES, self._metrics
            ) as phase:
                if file_renames.failed > 0:
                    logger.warning(
                        "Skipping folder renames because file renames failed"
                    )
                    folder_renames = WorkSummary(skipped=len(items))
                else:
                    folder_renames = self._rename_folders(items, failures)
                phase.record_work(folder_renames)
            return self._finish_scan(
                len(items), analysis, file_renames, folder_renames, failures
            )

    def _analyze_media(self) -> tuple[_WorkOutcome, ArrOperationError | None]:
        if self.dry_run or not self.analyze_files:
            return _WorkOutcome.SKIPPED, None

        try:
            if not self.adapter.is_media_analysis_enabled():
                logger.warning("Media analysis is disabled in the Arr service")
                return _WorkOutcome.SKIPPED, None

            logger.info("Starting media analysis")
            command_id = self.adapter.start_media_analysis()
            self._wait_for_command(command_id, "analysis", "media analysis")
        except ArrOperationError as error:
            return _WorkOutcome.FAILED, error

        logger.info("Media analysis completed successfully")
        return _WorkOutcome.SUCCEEDED, None

    def _summarize_analysis(
        self,
        outcome: _WorkOutcome,
        error: ArrOperationError | None,
        items: Sequence[MediaItem],
        failures: list[ScanFailure],
    ) -> WorkSummary:
        if error is not None:
            self._record_failure(
                failures,
                ScanPhase.ANALYSIS,
                tuple(item.id for item in items),
                error,
            )
        return self._summarize(outcome for _ in items)

    def _rename_files(
        self, items: list[MediaItem], failures: list[ScanFailure]
    ) -> WorkSummary:
        outcomes: dict[int, _WorkOutcome] = {}
        candidates: list[FileRenameCandidate] = []
        planned = 0

        for item in items:
            with (
                bound_contextvars(item=item.title),
                item_span(self._item_tracer, "file_preview", item) as span,
            ):
                try:
                    candidate = self.adapter.get_file_rename_candidate(item)
                except ArrOperationError as error:
                    mark_exception(span, error)
                    outcomes[item.id] = _WorkOutcome.FAILED
                    self._record_failure(
                        failures, ScanPhase.FILE_RENAMES, (item.id,), error
                    )
                    continue

                if candidate is None:
                    logger.debug("No files need renaming")
                    set_outcome(span, "skipped")
                    outcomes[item.id] = _WorkOutcome.SKIPPED
                    continue

                if self.dry_run:
                    for file in candidate.files:
                        _log_preview(
                            "Would rename file",
                            file.existing_path,
                            file.new_path,
                            file_id=file.file_id,
                        )
                    planned += len(candidate.files)
                    set_outcome(span, "planned")
                else:
                    candidates.append(candidate)
                    set_outcome(span, "success")

        if not candidates:
            return self._summarize(outcomes.values(), planned=planned)

        candidate_ids = tuple(candidate.item.id for candidate in candidates)
        candidates_by_id = {candidate.item.id: candidate for candidate in candidates}
        try:
            batches = self.adapter.build_file_rename_batches(candidates)
        except ArrOperationError as error:
            for item_id in candidate_ids:
                outcomes[item_id] = _WorkOutcome.FAILED
            self._record_failure(failures, ScanPhase.FILE_RENAMES, candidate_ids, error)
            return self._summarize(outcomes.values())

        batched_item_ids = [item_id for batch in batches for item_id in batch.item_ids]
        if Counter(batched_item_ids) != Counter(candidate_ids):
            raise ValueError(
                "File rename batches must contain every candidate exactly once"
            )

        for batch in batches:
            logger.info(
                "Renaming files",
                batch=batch.description,
                file_count=len(batch.file_ids),
            )
            try:
                with batch_context(batch):
                    command_id = self.adapter.start_file_rename(batch)
                    self._wait_for_command(
                        command_id, "file_rename", f"file rename: {batch.description}"
                    )
            except ArrOperationError as error:
                for item_id in batch.item_ids:
                    outcomes[item_id] = _WorkOutcome.FAILED
                self._record_failure(
                    failures, ScanPhase.FILE_RENAMES, batch.item_ids, error
                )
                continue

            for item_id in batch.item_ids:
                candidate = candidates_by_id[item_id]
                item = candidate.item
                with item_span(self._item_tracer, "file_verification", item) as span:
                    try:
                        remaining = self.adapter.get_file_rename_candidate(item)
                        if remaining is not None:
                            raise ArrOperationError(
                                f"File rename incomplete for {item.title}: "
                                f"file ID{'s' if len(remaining.file_ids) != 1 else ''} "
                                f"{list(remaining.file_ids)} still "
                                f"need{'s' if len(remaining.file_ids) == 1 else ''} renaming "
                                f"after command {command_id}; check the Arr service logs for "
                                "filename collisions or file access errors"
                            )
                    except ArrOperationError as error:
                        mark_exception(span, error)
                        outcomes[item_id] = _WorkOutcome.FAILED
                        self._record_failure(
                            failures, ScanPhase.FILE_RENAMES, (item_id,), error
                        )
                        continue

                    set_outcome(span, "success")
                    outcomes[item_id] = _WorkOutcome.SUCCEEDED
                    self._metrics.record_verified_files(candidate.file_ids)
                    logger.info(
                        "File rename completed successfully",
                        item=item.title,
                        description=candidate.description,
                        file_count=len(candidate.file_ids),
                    )

        return self._summarize(outcomes.values())

    def _rename_folders(
        self, items: list[MediaItem], failures: list[ScanFailure]
    ) -> WorkSummary:
        if not self.rename_folders:
            return WorkSummary(skipped=len(items))

        outcomes: dict[int, _WorkOutcome] = {}
        try:
            root_folders = self.adapter.list_root_folders()
        except ArrOperationError as error:
            item_ids = tuple(item.id for item in items)
            self._record_failure(failures, ScanPhase.FOLDER_RENAMES, item_ids, error)
            return WorkSummary(failed=len(items))

        grouped_items: dict[str, list[MediaItem]] = {}
        planned = 0
        for item in items:
            with (
                bound_contextvars(item=item.title),
                item_span(self._item_tracer, "folder_preview", item) as span,
            ):
                root_folder = self._find_root_folder(item, root_folders)
                try:
                    if root_folder is None:
                        logger.debug("Unmatched media path", path=item.path)
                        raise ArrOperationError(
                            f"No root folder matches media item {item.id}"
                        )
                    expected_folder_name = self.adapter.get_expected_folder_name(item)
                except ArrOperationError as error:
                    mark_exception(span, error)
                    outcomes[item.id] = _WorkOutcome.FAILED
                    self._record_failure(
                        failures, ScanPhase.FOLDER_RENAMES, (item.id,), error
                    )
                    continue

                expected_path = PurePosixPath(root_folder) / expected_folder_name
                if expected_path == PurePosixPath(item.path):
                    logger.debug("Media folder is already correctly named")
                    set_outcome(span, "skipped")
                    outcomes[item.id] = _WorkOutcome.SKIPPED
                    continue

                if self.dry_run:
                    _log_preview("Would rename folder", item.path, str(expected_path))
                    planned += 1
                    set_outcome(span, "planned")
                else:
                    grouped_items.setdefault(root_folder, []).append(item)
                    set_outcome(span, "success")

        for root_folder, batch_items in grouped_items.items():
            batch = FolderRenameBatch(root_folder, tuple(batch_items))
            logger.info("Renaming folders", titles=batch.titles)
            try:
                with batch_context(batch):
                    move_command_id = self.adapter.move_folder(batch)
                    if move_command_id is not None:
                        self._wait_for_command(
                            move_command_id,
                            "folder_move",
                            f"folder move: {', '.join(batch.titles)}",
                        )
                    command_id = self.adapter.start_folder_rescan(batch)
                    self._wait_for_command(
                        command_id,
                        "folder_rescan",
                        f"folder rescan: {', '.join(batch.titles)}",
                    )
            except ArrOperationError as error:
                for item_id in batch.item_ids:
                    outcomes[item_id] = _WorkOutcome.FAILED
                self._record_failure(
                    failures, ScanPhase.FOLDER_RENAMES, batch.item_ids, error
                )
                continue

            for item_id in batch.item_ids:
                outcomes[item_id] = _WorkOutcome.SUCCEEDED
            logger.info("Folder workflow completed successfully", titles=batch.titles)

        return self._summarize(outcomes.values(), planned=planned)

    def _wait_for_command(
        self,
        command_id: int,
        command: Literal["analysis", "file_rename", "folder_move", "folder_rescan"],
        description: str,
    ) -> None:
        with command_span(self._polling_tracer, command, command_id) as span:
            started_at = time.monotonic()
            attempts = 0
            while True:
                attempts += 1
                span.set_attribute("renamarr.poll_attempts", attempts)
                try:
                    status = self.adapter.get_command_status(command_id)
                except Exception:
                    span.set_attribute("renamarr.failure_reason", "lookup_failed")
                    raise
                if status.completed:
                    break

                elapsed_seconds = time.monotonic() - started_at
                if self._deadline_exceeded(elapsed_seconds, inclusive=True):
                    self._raise_timeout(command_id, description, span)
                time.sleep(
                    min(
                        self.command_polling.check_interval_seconds,
                        self.command_polling.timeout_seconds - elapsed_seconds,
                    )
                )
                if self._deadline_exceeded(
                    time.monotonic() - started_at, inclusive=False
                ):
                    self._raise_timeout(command_id, description, span)

            if not status.successful:
                span.set_attribute("renamarr.failure_reason", "unsuccessful")
                normalized_description = description[:1].upper() + description[1:]
                raise ArrOperationError(
                    f"{normalized_description} command {command_id} completed unsuccessfully"
                )
            set_outcome(span, "success")

    def _deadline_exceeded(self, elapsed_seconds: float, *, inclusive: bool) -> bool:
        if inclusive:
            return elapsed_seconds >= self.command_polling.timeout_seconds
        return elapsed_seconds > self.command_polling.timeout_seconds

    def _raise_timeout(self, command_id: int, description: str, span: Span) -> NoReturn:
        span.set_attribute("renamarr.failure_reason", "timeout")
        raise ArrOperationError(
            f"Timed out waiting for {description} command {command_id} "
            f"after {self.command_polling.timeout_seconds} seconds"
        )

    @staticmethod
    def _find_root_folder(item: MediaItem, root_folders: list[str]) -> str | None:
        item_path = PurePosixPath(item.path)
        matching_roots = [
            (PurePosixPath(root_folder), root_folder)
            for root_folder in root_folders
            if PurePosixPath(root_folder) == item_path
            or PurePosixPath(root_folder) in item_path.parents
        ]
        if not matching_roots:
            return None
        return max(matching_roots, key=lambda match: len(match[0].parts))[1]

    @staticmethod
    def _summarize(
        outcomes: Iterable[_WorkOutcome], *, planned: int = 0
    ) -> WorkSummary:
        counts = Counter(outcomes)
        return WorkSummary(
            planned=planned,
            success=counts[_WorkOutcome.SUCCEEDED],
            failed=counts[_WorkOutcome.FAILED],
            skipped=counts[_WorkOutcome.SKIPPED],
        )

    @staticmethod
    def _record_failure(
        failures: list[ScanFailure],
        phase: ScanPhase,
        item_ids: tuple[int, ...],
        error: ArrOperationError,
    ) -> None:
        logger.error("Arr operation failed", phase=phase.value, error=str(error))
        failures.append(ScanFailure(phase, item_ids, str(error)))

    def _finish_scan(
        self,
        items_found: int,
        analysis: WorkSummary,
        file_renames: WorkSummary,
        folder_renames: WorkSummary,
        failures: list[ScanFailure],
    ) -> ScanResult:
        result = ScanResult(
            dry_run=self.dry_run,
            items_found=items_found,
            analysis=analysis,
            file_renames=file_renames,
            folder_renames=folder_renames,
            failures=tuple(failures),
        )
        logger.debug(
            "Media analysis results",
            items_found=items_found,
            **analysis.counters(ScanPhase.ANALYSIS),
        )
        summary = result.counters()
        if self.dry_run:
            log = logger.info if result.successful else logger.error
            log("Dry run complete", **summary)
        elif result.successful:
            logger.info("Finished Renamarr successfully", **summary)
        else:
            logger.error("Finished Renamarr with failures", **summary)
        return result
