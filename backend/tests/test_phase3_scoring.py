"""Pure unit tests for cricket scoring rules and delivery validation (no DB)."""

from __future__ import annotations

from pydantic import ValidationError
import pytest

from app.models.match import SimulateBallRequest
from app.services.cricket_rules import (
    apply_delivery_to_scoreboard,
    build_initial_scoreboard,
    compute_overs_display,
    compute_run_rate,
    normalize_delivery_request,
)


def _apply(sb: dict, **kwargs):
    req = SimulateBallRequest(**kwargs)
    delivery = normalize_delivery_request(req, sb)
    res = apply_delivery_to_scoreboard(
        scoreboard=sb,
        delivery=delivery,
        batting_code="IND",
        bowling_code="AUS",
        max_overs=20,
    )
    return res, res.next_scoreboard


def test_overs_and_run_rate_helpers() -> None:
    assert compute_overs_display(0) == "0.0"
    assert compute_overs_display(1) == "0.1"
    assert compute_overs_display(5) == "0.5"
    assert compute_overs_display(6) == "1.0"
    assert compute_overs_display(14) == "2.2"
    assert compute_overs_display(120) == "20.0"

    assert compute_run_rate(0, 0) == 0.0
    assert compute_run_rate(10, 0) == 0.0
    assert compute_run_rate(6, 6) == 6.0
    assert compute_run_rate(1, 1) == 6.0
    assert compute_run_rate(22, 14) == 9.43


def test_dot_single_four_six_and_separate_tracking() -> None:
    sb = build_initial_scoreboard("IND", "AUS")

    res, sb = _apply(sb, event_type="dot")
    assert res.ball_fields["is_legal"] is True
    assert res.ball_fields["over_ball_label"] == "0.1"
    assert sb["runs"] == 0 and sb["legal_balls"] == 1 and sb["overs_display"] == "0.1"
    assert sb["run_rate"] == 0.0

    # Single rotates strike
    striker_before = sb["striker"]
    non_striker_before = sb["non_striker"]
    res, sb = _apply(sb, event_type="run", runs_batter=1)
    assert sb["runs"] == 1 and sb["runs_batter"] == 1 and sb["extras"] == 0
    assert sb["legal_balls"] == 2 and sb["overs_display"] == "0.2"
    assert sb["run_rate"] == 3.0
    assert sb["striker"] == non_striker_before
    assert sb["non_striker"] == striker_before

    # Double keeps strike
    res, sb = _apply(sb, event_type="run", runs_batter=2)
    assert sb["runs"] == 3 and sb["legal_balls"] == 3 and sb["overs_display"] == "0.3"
    assert sb["striker"] == non_striker_before

    # Four
    res, sb = _apply(sb, event_type="four")
    assert sb["runs"] == 7 and sb["runs_batter"] == 7 and sb["fours"] == 1
    assert sb["legal_balls"] == 4 and sb["overs_display"] == "0.4"

    # Six
    res, sb = _apply(sb, event_type="six")
    assert sb["runs"] == 13 and sb["runs_batter"] == 13 and sb["sixes"] == 1
    assert sb["legal_balls"] == 5 and sb["overs_display"] == "0.5"
    assert sb["run_rate"] == round((13 * 6) / 5, 2)


def test_wicket_increments_wickets_and_brings_new_batter() -> None:
    sb = build_initial_scoreboard("IND", "AUS")
    res, sb = _apply(sb, event_type="wicket", wicket_kind="bowled")

    assert res.ball_fields["is_legal"] is True
    assert res.ball_fields["is_wicket"] is True
    assert res.ball_fields["wicket_kind"] == "bowled"
    assert res.ball_fields["over_ball_label"] == "0.1 (W)"
    assert sb["wickets"] == 1
    assert sb["legal_balls"] == 1
    assert sb["runs"] == 0
    assert sb["striker"] == "V. Kohli"  # 3rd batter replaces dismissed opener


def test_wide_no_ball_bye_and_leg_bye_rules() -> None:
    sb = build_initial_scoreboard("IND", "AUS")

    # Wide: illegal, adds extra, legal_balls stays 0
    res, sb = _apply(sb, event_type="wide", runs_extra=1)
    assert res.ball_fields["is_legal"] is False
    assert res.ball_fields["over_ball_label"] == "0.1 (WD)"
    assert sb["runs"] == 1 and sb["runs_batter"] == 0 and sb["extras"] == 1
    assert sb["extras_breakdown"]["wides"] == 1
    assert sb["legal_balls"] == 0 and sb["overs_display"] == "0.0"
    assert sb["run_rate"] == 0.0

    # No-ball with batter hitting a 4: illegal, batter gets 4, extras gets 1, team gets 5
    res, sb = _apply(sb, event_type="no_ball", runs_batter=4, runs_extra=1)
    assert res.ball_fields["is_legal"] is False
    assert res.ball_fields["over_ball_label"] == "0.1 (NB)"
    assert res.ball_fields["runs_total"] == 5
    assert sb["runs"] == 6 and sb["runs_batter"] == 4 and sb["extras"] == 2
    assert sb["extras_breakdown"]["no_balls"] == 1
    assert sb["fours"] == 1
    assert sb["legal_balls"] == 0 and sb["overs_display"] == "0.0"

    # Bye: legal, batter runs 0, extras +1
    res, sb = _apply(sb, event_type="bye", runs_extra=1)
    assert res.ball_fields["is_legal"] is True
    assert sb["runs"] == 7 and sb["runs_batter"] == 4 and sb["extras"] == 3
    assert sb["extras_breakdown"]["byes"] == 1
    assert sb["legal_balls"] == 1 and sb["overs_display"] == "0.1"

    # Leg-bye: legal, batter runs 0, extras +2
    res, sb = _apply(sb, event_type="leg_bye", runs_extra=2)
    assert res.ball_fields["is_legal"] is True
    assert sb["runs"] == 9 and sb["runs_batter"] == 4 and sb["extras"] == 5
    assert sb["extras_breakdown"]["leg_byes"] == 2
    assert sb["legal_balls"] == 2 and sb["overs_display"] == "0.2"
    assert sb["run_rate"] == 27.0


def test_six_legal_balls_complete_over_and_rotate_bowler() -> None:
    sb = build_initial_scoreboard("IND", "AUS")
    first_bowler = sb["bowler"]

    for i in range(6):
        res, sb = _apply(sb, event_type="run", runs_batter=1)
        assert res.ball_fields["over"] == 1
        assert res.ball_fields["ball_in_over"] == i + 1

    assert sb["runs"] == 6
    assert sb["legal_balls"] == 6
    assert sb["overs_display"] == "1.0"
    assert sb["run_rate"] == 6.0
    assert sb["current_over"] == 2
    assert sb["next_ball_in_over"] == 1
    assert sb["delivery_attempt_in_over"] == 0
    assert sb["bowler"] != first_bowler


def test_wide_followed_by_six_legal_deliveries() -> None:
    sb = build_initial_scoreboard("IND", "AUS")
    res, sb = _apply(sb, event_type="wide", runs_extra=1)
    assert res.ball_fields["delivery_attempt"] == 1
    assert sb["legal_balls"] == 0 and sb["current_over"] == 1

    for i in range(6):
        res, sb = _apply(sb, event_type="dot")
        assert res.ball_fields["over"] == 1
        assert res.ball_fields["ball_in_over"] == i + 1
        assert res.ball_fields["delivery_attempt"] == i + 2

    assert sb["runs"] == 1
    assert sb["extras"] == 1
    assert sb["runs_batter"] == 0
    assert sb["legal_balls"] == 6
    assert sb["overs_display"] == "1.0"
    assert sb["run_rate"] == 1.0
    assert sb["current_over"] == 2


def test_no_ball_followed_by_six_legal_deliveries() -> None:
    sb = build_initial_scoreboard("IND", "AUS")
    res, sb = _apply(sb, event_type="no_ball", runs_batter=2, runs_extra=1)
    assert res.ball_fields["delivery_attempt"] == 1
    assert sb["legal_balls"] == 0 and sb["current_over"] == 1

    for _ in range(5):
        res, sb = _apply(sb, event_type="dot")
        assert sb["current_over"] == 1  # Not over yet!

    res, sb = _apply(sb, event_type="four")
    assert res.ball_fields["delivery_attempt"] == 7
    assert res.ball_fields["over_ball_label"] == "0.6"
    assert sb["runs"] == 7
    assert sb["runs_batter"] == 6
    assert sb["extras"] == 1
    assert sb["legal_balls"] == 6
    assert sb["overs_display"] == "1.0"
    assert sb["run_rate"] == 7.0
    assert sb["current_over"] == 2


def test_contradictory_delivery_payloads_rejected() -> None:
    invalid_cases = [
        {"event_type": "dot", "runs_batter": 1},
        {"event_type": "dot", "is_wicket": True},
        {"event_type": "four", "runs_batter": 6},
        {"event_type": "six", "runs_batter": 4},
        {"event_type": "wide", "runs_batter": 2},
        {"event_type": "wide", "extra_type": "no_ball"},
        {"event_type": "bye", "runs_batter": 1},
        {"event_type": "leg_bye", "runs_extra": 0},
        {"event_type": "wicket", "is_wicket": False},
        {"event_type": "run", "runs_batter": 1, "wicket_kind": "bowled"},
        {"runs_batter": 4},  # missing event_type
        {"event_type": "six", "role": "admin"},  # extra field forbidden
    ]
    for payload in invalid_cases:
        with pytest.raises(ValidationError):
            SimulateBallRequest(**payload)


def test_wide_extra_runs_rotate_strike_and_stumping_on_10th_wicket() -> None:
    sb = build_initial_scoreboard("IND", "AUS")
    striker_before, non_striker_before = sb["striker"], sb["non_striker"]

    # Wide + 1 run run (runs_extra=2) rotates strike without advancing legal_balls
    res, sb = _apply(sb, event_type="wide", runs_extra=2)
    assert res.ball_fields["is_legal"] is False
    assert sb["runs"] == 2 and sb["extras"] == 2 and sb["legal_balls"] == 0
    assert sb["striker"] == non_striker_before
    assert sb["non_striker"] == striker_before

    # Simulate 9 wickets then a stumping off a wide -> all_out without legal ball increment
    sb["wickets"] = 9
    legal_before = sb["legal_balls"]
    res, sb = _apply(sb, event_type="wide", runs_extra=1, is_wicket=True, wicket_kind="stumped")
    assert res.ball_fields["is_legal"] is False
    assert res.ball_fields["is_wicket"] is True
    assert res.ball_fields["wicket_kind"] == "stumped"
    assert res.innings_completed is True
    assert res.completion_reason == "all_out"
    assert sb["wickets"] == 10
    assert sb["legal_balls"] == legal_before


def test_no_ball_single_rotates_strike_and_overs_completed_at_120_balls() -> None:
    sb = build_initial_scoreboard("IND", "AUS")
    striker_before, non_striker_before = sb["striker"], sb["non_striker"]

    # No-ball with 1 batter run: runs_total=2, crossed_runs=1 -> strike rotates
    res, sb = _apply(sb, event_type="no_ball", runs_batter=1, runs_extra=1)
    assert res.ball_fields["is_legal"] is False
    assert res.ball_fields["runs_total"] == 2
    assert sb["runs_batter"] == 1 and sb["extras"] == 1 and sb["legal_balls"] == 0
    assert sb["striker"] == non_striker_before
    assert sb["non_striker"] == striker_before

    # Advance to 119 legal balls and bowl the 120th legal ball (dot)
    sb["legal_balls"] = 119
    sb["current_over"] = 20
    sb["next_ball_in_over"] = 6
    sb["delivery_attempt_in_over"] = 5
    res, sb = _apply(sb, event_type="dot")
    assert res.ball_fields["over"] == 20
    assert res.ball_fields["ball_in_over"] == 6
    assert res.ball_fields["over_ball_label"] == "19.6"
    assert res.scoreboard_snapshot["legal_balls"] == 120
    assert res.scoreboard_snapshot["overs_display"] == "20.0"
    assert res.innings_completed is True
    assert res.completion_reason == "overs_completed"
