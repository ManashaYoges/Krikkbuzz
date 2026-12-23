"""Prediction locking, idempotent over scoring, reconciliation, and leaderboard service."""

from __future__ import annotations

from datetime import datetime, timezone
import logging
from typing import Any

from fastapi import status
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern

from app.core.exceptions import AppError
from app.models.auth import UserPublic
from app.models.prediction import (
    LeaderboardEntry,
    LeaderboardResponse,
    PredictionCreateRequest,
    PredictionCreateResponse,
    PredictionPublic,
    bucket_for_runs,
    score_prediction,
)
from app.repositories.ball_repository import BallRepository
from app.repositories.leaderboard_repository import LeaderboardRepository
from app.repositories.match_repository import MatchRepository
from app.repositories.prediction_repository import (
    DuplicatePredictionError,
    PredictionRepository,
)
from app.services.cricket_rules import DEFAULT_MAX_OVERS
from app.ws.manager import ConnectionManager

logger = logging.getLogger(__name__)


def _prediction_doc_to_public(doc: dict[str, Any]) -> PredictionPublic:
    return PredictionPublic(
        id=str(doc["_id"]),
        match_id=str(doc["match_id"]),
        cycle=int(doc["cycle"]),
        innings=int(doc["innings"]),
        over=int(doc["over"]),
        user_id=str(doc["user_id"]),
        display_name=str(doc.get("display_name", "")),
        bucket=doc["bucket"],
        status=doc["status"],
        actual_runs=doc.get("actual_runs"),
        actual_bucket=doc.get("actual_bucket"),
        result=doc.get("result"),
        points=int(doc.get("points", 0)),
        created_at=doc["created_at"],
        scored_at=doc.get("scored_at"),
    )


def _leaderboard_docs_to_entries(docs: list[dict[str, Any]]) -> list[LeaderboardEntry]:
    return [
        LeaderboardEntry(
            rank=idx + 1,
            user_id=str(doc["user_id"]),
            display_name=str(doc.get("display_name", "")),
            total_points=int(doc.get("total_points", 0)),
            correct_predictions=int(doc.get("correct_predictions", 0)),
            partial_predictions=int(doc.get("partial_predictions", 0)),
            total_predictions=int(doc.get("total_predictions", 0)),
            updated_at=doc["updated_at"],
        )
        for idx, doc in enumerate(docs)
    ]


class PredictionService:
    """Coordinates prediction submission/locking, idempotent scoring, and leaderboards.

    Locking & concurrency strategy:
    - Shares the authoritative per-match ``asyncio.Lock`` owned by ``MatchService``
      so prediction creation and delivery ingestion never race in-process.
    - Reads both ``matches.scoreboard.delivery_attempt_in_over`` and the persisted
      ``balls`` collection for ``(match_id, cycle, innings, over)`` inside a MongoDB
      ACID transaction (when running on a replica set / Atlas). Any delivery attempt —
      including a wide or no-ball — locks the over immediately.
    - Enforces uniqueness via the compound unique index
      ``(match_id, cycle, innings, over, user_id)``.
    - Scoring transitions ``status: "pending" -> "scored"`` conditionally and updates
      ``leaderboard`` inside the same transaction so duplicate events, retries, or
      restarts can never award points twice.
    """

    def __init__(
        self,
        match_repo: MatchRepository,
        ball_repo: BallRepository,
        prediction_repo: PredictionRepository,
        leaderboard_repo: LeaderboardRepository,
        *,
        ws_manager: ConnectionManager | None = None,
        match_service: Any = None,
        client: Any = None,
    ) -> None:
        self._match_repo = match_repo
        self._ball_repo = ball_repo
        self._prediction_repo = prediction_repo
        self._leaderboard_repo = leaderboard_repo
        self._ws_manager = ws_manager
        self._match_service = match_service
        self._client = client if client is not None else self._infer_client(match_repo)

    @staticmethod
    def _infer_client(match_repo: MatchRepository) -> Any:
        collection = getattr(match_repo, "_collection", None)
        database = getattr(collection, "database", None)
        return getattr(database, "client", None)

    def bind_match_service(self, match_service: Any) -> None:
        """Bind the owning ``MatchService`` so locking & txn detection are shared."""
        self._match_service = match_service

    def _lock_for(self, match_id: str) -> Any:
        if self._match_service is not None:
            return self._match_service.lock_for(match_id)
        # Standalone usage fallback (tests without MatchService)
        import asyncio

        return asyncio.Lock()

    async def _supports_transactions(self) -> bool:
        if self._match_service is not None:
            return await self._match_service.supports_transactions()
        if self._client is None or not hasattr(self._client, "start_session"):
            return False
        database = getattr(getattr(self._match_repo, "_collection", None), "database", None)
        if database is None or not hasattr(database, "command"):
            return False
        try:
            hello = await database.command("hello")
            return bool(hello.get("setName") or hello.get("msg") == "isdbgrid")
        except Exception:
            return False

    async def _create_prediction_in_session(
        self,
        match_id: str,
        payload: PredictionCreateRequest,
        current_user: UserPublic,
        *,
        session: Any = None,
    ) -> dict[str, Any]:
        match_doc = await self._match_repo.find_by_id(match_id, session=session)
        if match_doc is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Match '{match_id}' was not found.",
                code="MATCH_NOT_FOUND",
            )

        if match_doc.get("status") == "completed":
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail="Predictions are closed because this match is completed.",
                code="MATCH_COMPLETED",
            )

        max_overs = int(match_doc.get("max_overs", DEFAULT_MAX_OVERS))
        if payload.over > max_overs:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Over must be between 1 and {max_overs}.",
                code="INVALID_OVER",
            )

        cycle = int(match_doc.get("cycle", 1))
        active_innings = int(match_doc.get("innings", 1 if cycle % 2 == 1 else 2))
        if payload.innings != active_innings:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Predictions are only accepted for the active innings ({active_innings}).",
                code="PREDICTION_INNINGS_LOCKED",
            )

        scoreboard = match_doc.get("scoreboard") or {}
        legal_balls = int(scoreboard.get("legal_balls", 0))
        current_over = int(scoreboard.get("current_over", (legal_balls // 6) + 1))
        delivery_attempt_in_over = int(scoreboard.get("delivery_attempt_in_over", 0))

        if payload.over < current_over:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Over {payload.over} is already completed and locked for predictions.",
                code="PREDICTION_OVER_LOCKED",
            )

        # Authoritative lock check: ANY delivery attempt (including wide or no-ball) locks the over.
        if payload.over == current_over:
            over_started = delivery_attempt_in_over > 0 or await self._ball_repo.has_delivery_in_over(
                match_id,
                cycle,
                active_innings,
                payload.over,
                session=session,
            )
            if over_started:
                raise AppError(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Over {payload.over} has already started and is locked for predictions.",
                    code="PREDICTION_OVER_LOCKED",
                )

        now = datetime.now(timezone.utc)
        display_name = current_user.name or current_user.username
        doc: dict[str, Any] = {
            "match_id": match_id,
            "cycle": cycle,
            "innings": active_innings,
            "over": payload.over,
            "user_id": current_user.id,
            "display_name": display_name,
            "bucket": payload.bucket,
            "status": "pending",
            "actual_runs": None,
            "actual_bucket": None,
            "result": None,
            "points": 0,
            "created_at": now,
            "scored_at": None,
        }
        try:
            return await self._prediction_repo.insert_prediction(doc, session=session)
        except DuplicatePredictionError as exc:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"You have already submitted a prediction for innings {active_innings}, over {payload.over}.",
                code="PREDICTION_DUPLICATE",
            ) from exc

    async def create_prediction(
        self,
        match_id: str,
        payload: PredictionCreateRequest,
        current_user: UserPublic,
    ) -> PredictionCreateResponse:
        """Validate locking against authoritative match state and persist a fan prediction."""
        async with self._lock_for(match_id):
            if await self._supports_transactions():
                async with await self._client.start_session() as session:
                    async def _txn(active_session: Any) -> dict[str, Any]:
                        return await self._create_prediction_in_session(
                            match_id,
                            payload,
                            current_user,
                            session=active_session,
                        )

                    persisted = await session.with_transaction(
                        _txn,
                        read_concern=ReadConcern("snapshot"),
                        write_concern=WriteConcern("majority"),
                    )
            else:
                persisted = await self._create_prediction_in_session(
                    match_id,
                    payload,
                    current_user,
                    session=None,
                )

        return PredictionCreateResponse(prediction=_prediction_doc_to_public(persisted))

    async def settle_over_in_session(
        self,
        match_id: str,
        cycle: int,
        innings: int,
        over: int,
        *,
        session: Any = None,
        scored_at: datetime | None = None,
    ) -> dict[str, Any] | None:
        """Idempotently score all pending predictions for a completed (or final partial) over.

        Calculates ``actual_runs`` by summing ``runs_total`` across ALL persisted
        deliveries (including wides, no-balls, byes, and leg-byes) for
        ``(match_id, cycle, innings, over)``.

        Returns a settlement summary dict if at least one prediction transitioned
        ``pending -> scored``; returns ``None`` if there were no pending predictions.
        """
        pending = await self._prediction_repo.find_pending_for_over(
            match_id,
            cycle,
            innings,
            over,
            session=session,
        )
        if not pending:
            return None

        over_balls = await self._ball_repo.get_balls_for_over(
            match_id,
            cycle,
            innings,
            over,
            session=session,
        )
        if not over_balls:
            return None

        actual_runs = sum(int(ball.get("runs_total", 0)) for ball in over_balls)
        actual_bucket = bucket_for_runs(actual_runs)
        ts = scored_at if scored_at is not None else datetime.now(timezone.utc)

        scored_count = 0
        total_points_awarded = 0
        for pred in pending:
            predicted_bucket = pred["bucket"]
            _, result, points = score_prediction(predicted_bucket, actual_runs)
            flipped = await self._prediction_repo.mark_scored(
                pred["_id"],
                actual_runs=actual_runs,
                actual_bucket=actual_bucket,
                result=result,
                points=points,
                scored_at=ts,
                session=session,
            )
            if flipped is None:
                # Already scored or voided by another caller — never double-award.
                continue

            scored_count += 1
            total_points_awarded += points
            await self._leaderboard_repo.increment_user_score(
                match_id=match_id,
                user_id=str(pred["user_id"]),
                display_name=str(pred.get("display_name", "")),
                points=points,
                is_exact=(result == "exact"),
                is_partial=(result == "partial"),
                updated_at=ts,
                session=session,
            )

        if scored_count == 0:
            return None

        logger.info(
            "Settled predictions for match='%s' cycle=%d innings=%d over=%d actual_runs=%d bucket=%s scored=%d",
            match_id,
            cycle,
            innings,
            over,
            actual_runs,
            actual_bucket,
            scored_count,
        )
        return {
            "cycle": cycle,
            "innings": innings,
            "over": over,
            "actual_runs": actual_runs,
            "actual_bucket": actual_bucket,
            "scored_count": scored_count,
            "total_points_awarded": total_points_awarded,
        }

    async def void_unstarted_overs_in_session(
        self,
        match_id: str,
        cycle: int,
        innings: int,
        after_over: int,
        *,
        session: Any = None,
        scored_at: datetime | None = None,
    ) -> int:
        """Void pending predictions for unstarted future overs after an innings ends early."""
        pending_future = await self._prediction_repo.find_pending_after_over_in_cycle(
            match_id,
            cycle,
            innings,
            after_over,
            session=session,
        )
        if not pending_future:
            return 0

        ts = scored_at if scored_at is not None else datetime.now(timezone.utc)
        voided = 0
        for pred in pending_future:
            flipped = await self._prediction_repo.mark_void(
                pred["_id"],
                scored_at=ts,
                session=session,
            )
            if flipped is not None:
                voided += 1
        if voided:
            logger.info(
                "Voided %d unstarted prediction(s) for match='%s' cycle=%d innings=%d after_over=%d",
                voided,
                match_id,
                cycle,
                innings,
                after_over,
            )
        return voided

    async def settle_over(
        self,
        match_id: str,
        cycle: int,
        innings: int,
        over: int,
    ) -> dict[str, Any] | None:
        """Standalone idempotent over settlement (safe for retries, manual calls, and recovery)."""
        async with self._lock_for(match_id):
            if await self._supports_transactions():
                async with await self._client.start_session() as session:
                    async def _txn(active_session: Any) -> dict[str, Any] | None:
                        return await self.settle_over_in_session(
                            match_id,
                            cycle,
                            innings,
                            over,
                            session=active_session,
                        )

                    summary = await session.with_transaction(
                        _txn,
                        read_concern=ReadConcern("snapshot"),
                        write_concern=WriteConcern("majority"),
                    )
            else:
                summary = await self.settle_over_in_session(
                    match_id,
                    cycle,
                    innings,
                    over,
                    session=None,
                )

            if summary is not None and self._ws_manager is not None:
                await self.broadcast_settlement(match_id, summary)
            return summary

    async def reconcile_pending_predictions(self, match_id: str) -> int:
        """Settle completed overs or void unstarted ended-cycle overs after startup/crash."""
        match_doc = await self._match_repo.find_by_id(match_id)
        if match_doc is None:
            return 0

        pending = await self._prediction_repo.find_pending_for_match(match_id)
        if not pending:
            return 0

        active_cycle = int(match_doc.get("cycle", 1))
        sb = match_doc.get("scoreboard") or {}
        current_over = int(sb.get("current_over", (int(sb.get("legal_balls", 0)) // 6) + 1))
        is_completed = match_doc.get("status") == "completed"

        handled = 0
        seen_overs: set[tuple[int, int, int]] = set()
        for pred in pending:
            p_cycle = int(pred["cycle"])
            p_innings = int(pred["innings"])
            p_over = int(pred["over"])
            key = (p_cycle, p_innings, p_over)
            if key in seen_overs:
                continue

            should_finalize = (
                is_completed
                or p_cycle < active_cycle
                or (p_cycle == active_cycle and p_over < current_over)
            )
            if not should_finalize:
                continue

            seen_overs.add(key)
            has_balls = await self._ball_repo.has_delivery_in_over(
                match_id, p_cycle, p_innings, p_over
            )
            if has_balls:
                summary = await self.settle_over(match_id, p_cycle, p_innings, p_over)
                if summary is not None:
                    handled += int(summary["scored_count"])
            else:
                flipped = await self._prediction_repo.mark_void(
                    pred["_id"],
                    scored_at=datetime.now(timezone.utc),
                )
                if flipped is not None:
                    handled += 1
        return handled

    async def broadcast_settlement(
        self,
        match_id: str,
        summary: dict[str, Any],
    ) -> None:
        """Broadcast ``prediction_settled`` and updated ``leaderboard_update`` frames."""
        if self._ws_manager is None:
            return
        try:
            await self._ws_manager.broadcast_prediction_settled(match_id, summary)
            lb_docs = await self._leaderboard_repo.get_ranked(match_id, limit=20)
            entries = [e.model_dump(mode="json") for e in _leaderboard_docs_to_entries(lb_docs)]
            await self._ws_manager.broadcast_leaderboard_update(
                match_id,
                {
                    "scope": "cumulative_match",
                    "cycle": summary.get("cycle"),
                    "entries": entries,
                },
            )
        except Exception as exc:
            logger.warning(
                "WebSocket prediction/leaderboard broadcast failed for match '%s': %s",
                match_id,
                type(exc).__name__,
            )

    async def get_leaderboard(
        self,
        match_id: str,
        *,
        limit: int = 20,
    ) -> LeaderboardResponse:
        """Return deterministically ranked public leaderboard derived from MongoDB."""
        match_doc = await self._match_repo.find_by_id(match_id)
        if match_doc is None:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Match '{match_id}' was not found.",
                code="MATCH_NOT_FOUND",
            )

        rows = await self._leaderboard_repo.get_ranked(match_id, limit=limit)
        entries = _leaderboard_docs_to_entries(rows)
        updated_at = max((e.updated_at for e in entries), default=match_doc["updated_at"])
        return LeaderboardResponse(
            match_id=match_id,
            scope="cumulative_match",
            cycle=int(match_doc.get("cycle", 1)),
            updated_at=updated_at,
            entries=entries,
        )
