"""Pure cricket scoring rules, validation, and realistic delivery generation.

All calculations use integer legal-ball counts internally; ``overs_display``
and ``run_rate`` are derived outputs so floating-point drift cannot occur.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import random
from typing import Any

from app.models.match import BallEventType, ExtraType, SimulateBallRequest

DEMO_MATCH_ID = "demo"
DEFAULT_MAX_OVERS = 20
ALL_OUT_WICKETS = 10

TEAM_LINEUPS: dict[str, dict[str, list[str]]] = {
    "IND": {
        "batters": [
            "R. Sharma",
            "Y. Jaiswal",
            "V. Kohli",
            "S. Yadav",
            "R. Pant",
            "H. Pandya",
            "R. Jadeja",
            "A. Patel",
            "K. Yadav",
            "J. Bumrah",
            "M. Siraj",
        ],
        "bowlers": [
            "J. Bumrah",
            "M. Siraj",
            "A. Singh",
            "H. Pandya",
            "K. Yadav",
            "R. Jadeja",
        ],
    },
    "AUS": {
        "batters": [
            "T. Head",
            "D. Warner",
            "M. Marsh",
            "G. Maxwell",
            "M. Stoinis",
            "T. David",
            "M. Wade",
            "P. Cummins",
            "M. Starc",
            "A. Zampa",
            "J. Hazlewood",
        ],
        "bowlers": [
            "M. Starc",
            "J. Hazlewood",
            "P. Cummins",
            "A. Zampa",
            "G. Maxwell",
            "M. Stoinis",
        ],
    },
}

_WICKET_KINDS = ("caught", "bowled", "lbw", "run out", "stumped")
_EXTRA_SUFFIX = {
    "wide": "WD",
    "no_ball": "NB",
    "bye": "B",
    "leg_bye": "LB",
}

_DESCRIPTIONS: dict[str, list[str]] = {
    "dot": [
        "Solid forward defense back to the bowler.",
        "Beaten outside off stump on a good length.",
        "Punched straight to mid-off, no run.",
        "Tapped to point, fielder dives cleanly.",
    ],
    "run_1": [
        "Pushed into the mid-off gap for a quick single.",
        "Worked off the pads to deep square leg for one.",
        "Guided past backward point for a sharp single.",
    ],
    "run_2": [
        "Driven through cover, hustled back for two.",
        "Flicked behind square, comfortable brace.",
    ],
    "run_3": [
        "Timed cleanly through extra cover, chased down near the rope for three!",
    ],
    "four": [
        "Cracking cover drive races away to the boundary for four!",
        "Pulled firmly past mid-wicket — four runs!",
        "Threaded through point with exquisite timing for four!",
    ],
    "six": [
        "Launched high over long-on for a massive six!",
        "Picked up off the hips and deposited into the stands for six!",
        "Down the track and hammered straight over the sightscreen for six!",
    ],
    "wicket": [
        "Huge appeal and gone! Edge carried safely to the fielder.",
        "Clean bowled! Timber shattered by a pinpoint delivery.",
        "Trapped right in front — umpire raises the finger!",
        "Big shot mistimed straight to long-on, wicket falls!",
    ],
    "wide": [
        "Drifting down the leg side — umpire signals wide.",
        "Too wide outside off stump, called wide.",
    ],
    "no_ball": [
        "Overstepped the popping crease — no-ball called, free hit coming up!",
        "High full toss above waist height — no-ball signaled.",
    ],
    "bye": [
        "Beats batter and keeper, they sneak a bye.",
    ],
    "leg_bye": [
        "Deflects off the thigh pad towards square leg for a leg-bye.",
    ],
}

# Realistic T20 delivery distribution (sums to 100.0)
_EVENT_WEIGHTS: list[tuple[BallEventType, float]] = [
    ("dot", 28.0),
    ("run", 40.0),
    ("four", 11.0),
    ("six", 6.0),
    ("wicket", 5.0),
    ("wide", 5.0),
    ("no_ball", 2.0),
    ("bye", 1.5),
    ("leg_bye", 1.5),
]


@dataclass(frozen=True)
class NormalizedDelivery:
    """Validated, canonical representation of a single cricket delivery."""

    event_type: BallEventType
    is_legal: bool
    runs_batter: int
    runs_extra: int
    runs_total: int
    extra_type: ExtraType | None
    is_wicket: bool
    wicket_kind: str | None
    batter: str
    bowler: str
    description: str


@dataclass(frozen=True)
class DeliveryApplicationResult:
    """Outputs produced by applying a delivery to the match state."""

    ball_fields: dict[str, Any]
    scoreboard_snapshot: dict[str, Any]
    next_scoreboard: dict[str, Any]
    innings_completed: bool
    completion_reason: str | None


def compute_overs_display(legal_balls: int) -> str:
    """Return cricket overs string (e.g., ``14`` legal balls -> ``'2.2'``)."""
    if legal_balls < 0:
        raise ValueError("legal_balls cannot be negative.")
    return f"{legal_balls // 6}.{legal_balls % 6}"


def compute_run_rate(runs: int, legal_balls: int) -> float:
    """Return runs per legal over rounded to 2 decimal places (0.0 at 0 balls)."""
    if legal_balls <= 0:
        return 0.0
    return round((runs * 6) / legal_balls, 2)


def get_lineup(team_code: str) -> dict[str, list[str]]:
    """Return batting/bowling lineup for a known team code with safe fallback."""
    if team_code in TEAM_LINEUPS:
        return TEAM_LINEUPS[team_code]
    return {
        "batters": [f"{team_code} Batter {i}" for i in range(1, 12)],
        "bowlers": [f"{team_code} Bowler {i}" for i in range(1, 7)],
    }


def build_initial_scoreboard(batting_code: str, bowling_code: str) -> dict[str, Any]:
    """Build a fresh zeroed scoreboard dictionary for the start of an innings."""
    batters = get_lineup(batting_code)["batters"]
    bowlers = get_lineup(bowling_code)["bowlers"]
    return {
        "runs": 0,
        "runs_batter": 0,
        "wickets": 0,
        "legal_balls": 0,
        "overs_display": "0.0",
        "run_rate": 0.0,
        "extras": 0,
        "extras_breakdown": {
            "wides": 0,
            "no_balls": 0,
            "byes": 0,
            "leg_byes": 0,
        },
        "current_over": 1,
        "next_ball_in_over": 1,
        "delivery_attempt_in_over": 0,
        "fours": 0,
        "sixes": 0,
        "striker": batters[0],
        "non_striker": batters[1],
        "bowler": bowlers[0],
        "next_batter_index": 2,
        "bowler_index": 0,
        "last_ball_summary": "Match about to begin",
    }


def build_scoreboard_snapshot(scoreboard: dict[str, Any]) -> dict[str, Any]:
    """Extract the compact cumulative scoreboard snapshot for balls/API."""
    return {
        "runs": int(scoreboard["runs"]),
        "runs_batter": int(scoreboard.get("runs_batter", scoreboard["runs"] - scoreboard.get("extras", 0))),
        "wickets": int(scoreboard["wickets"]),
        "legal_balls": int(scoreboard["legal_balls"]),
        "overs_display": str(scoreboard["overs_display"]),
        "run_rate": float(scoreboard["run_rate"]),
        "extras": int(scoreboard.get("extras", 0)),
        "current_over": int(scoreboard["current_over"]),
    }


def build_summary_label(delivery: NormalizedDelivery) -> str:
    """Return a concise scoreboard summary string for the latest delivery."""
    if delivery.is_wicket:
        kind = f" ({delivery.wicket_kind})" if delivery.wicket_kind else ""
        if delivery.runs_total > 0:
            return f"OUT{kind} + {delivery.runs_total}"
        return f"WICKET{kind}"
    if delivery.event_type == "dot":
        return "Dot ball"
    if delivery.event_type == "four":
        return "FOUR!"
    if delivery.event_type == "six":
        return "SIX!"
    if delivery.event_type == "wide":
        return f"Wide (+{delivery.runs_total})"
    if delivery.event_type == "no_ball":
        return f"No-ball (+{delivery.runs_total})"
    if delivery.event_type == "bye":
        return f"{delivery.runs_total} bye" if delivery.runs_total == 1 else f"{delivery.runs_total} byes"
    if delivery.event_type == "leg_bye":
        return f"{delivery.runs_total} leg-bye" if delivery.runs_total == 1 else f"{delivery.runs_total} leg-byes"
    return "1 run" if delivery.runs_total == 1 else f"{delivery.runs_total} runs"


def generate_random_delivery(
    scoreboard: dict[str, Any],
    rng: random.Random | None = None,
    *,
    batter_override: str | None = None,
    bowler_override: str | None = None,
    description_override: str | None = None,
) -> NormalizedDelivery:
    """Generate a realistic, rules-compliant random delivery."""
    chooser = rng if rng is not None else random
    events = [item[0] for item in _EVENT_WEIGHTS]
    weights = [item[1] for item in _EVENT_WEIGHTS]
    event_type: BallEventType = chooser.choices(events, weights=weights, k=1)[0]

    runs_batter = 0
    runs_extra = 0
    extra_type: ExtraType | None = None
    is_wicket = False
    wicket_kind: str | None = None
    is_legal = True
    desc_key: str = event_type

    if event_type == "dot":
        pass
    elif event_type == "run":
        runs_batter = chooser.choices([1, 2, 3], weights=[72.0, 23.0, 5.0], k=1)[0]
        desc_key = f"run_{runs_batter}"
    elif event_type == "four":
        runs_batter = 4
    elif event_type == "six":
        runs_batter = 6
    elif event_type == "wicket":
        is_wicket = True
        wicket_kind = chooser.choice(_WICKET_KINDS)
    elif event_type == "wide":
        is_legal = False
        extra_type = "wide"
        runs_extra = chooser.choices([1, 2], weights=[90.0, 10.0], k=1)[0]
    elif event_type == "no_ball":
        is_legal = False
        extra_type = "no_ball"
        runs_extra = 1
        runs_batter = chooser.choices([0, 1, 2, 4], weights=[55.0, 25.0, 10.0, 10.0], k=1)[0]
    elif event_type == "bye":
        extra_type = "bye"
        runs_extra = chooser.choices([1, 2], weights=[85.0, 15.0], k=1)[0]
    elif event_type == "leg_bye":
        extra_type = "leg_bye"
        runs_extra = chooser.choices([1, 2], weights=[85.0, 15.0], k=1)[0]

    batter = batter_override or scoreboard["striker"]
    bowler = bowler_override or scoreboard["bowler"]
    description = description_override or chooser.choice(_DESCRIPTIONS[desc_key])

    return NormalizedDelivery(
        event_type=event_type,
        is_legal=is_legal,
        runs_batter=runs_batter,
        runs_extra=runs_extra,
        runs_total=runs_batter + runs_extra,
        extra_type=extra_type,
        is_wicket=is_wicket,
        wicket_kind=wicket_kind,
        batter=batter,
        bowler=bowler,
        description=description,
    )


def normalize_delivery_request(
    req: SimulateBallRequest | None,
    scoreboard: dict[str, Any],
    rng: random.Random | None = None,
) -> NormalizedDelivery:
    """Validate and normalize an admin/explicit delivery request into canonical form."""
    if req is None or req.event_type is None:
        return generate_random_delivery(
            scoreboard,
            rng=rng,
            batter_override=req.batter if req else None,
            bowler_override=req.bowler if req else None,
            description_override=req.description if req else None,
        )

    et = req.event_type
    runs_batter = 0
    runs_extra = 0
    extra_type: ExtraType | None = None
    is_wicket = False
    wicket_kind: str | None = None
    is_legal = True
    desc_key: str = et

    if et == "dot":
        pass
    elif et == "run":
        runs_batter = req.runs_batter if req.runs_batter is not None else 1
        desc_key = f"run_{runs_batter}" if runs_batter in (1, 2, 3) else "run_1"
    elif et == "four":
        runs_batter = 4
    elif et == "six":
        runs_batter = 6
    elif et == "wicket":
        is_wicket = True
        runs_batter = req.runs_batter if req.runs_batter is not None else 0
        wicket_kind = req.wicket_kind or "caught"
    elif et == "wide":
        is_legal = False
        extra_type = "wide"
        runs_extra = req.runs_extra if req.runs_extra is not None else 1
        is_wicket = bool(req.is_wicket)
        wicket_kind = req.wicket_kind if is_wicket else None
    elif et == "no_ball":
        is_legal = False
        extra_type = "no_ball"
        runs_extra = req.runs_extra if req.runs_extra is not None else 1
        runs_batter = req.runs_batter if req.runs_batter is not None else 0
        is_wicket = bool(req.is_wicket)
        wicket_kind = req.wicket_kind if is_wicket else None
    elif et == "bye":
        extra_type = "bye"
        runs_extra = req.runs_extra if req.runs_extra is not None else 1
        is_wicket = bool(req.is_wicket)
        wicket_kind = req.wicket_kind if is_wicket else None
    elif et == "leg_bye":
        extra_type = "leg_bye"
        runs_extra = req.runs_extra if req.runs_extra is not None else 1
        is_wicket = bool(req.is_wicket)
        wicket_kind = req.wicket_kind if is_wicket else None

    batter = req.batter or scoreboard["striker"]
    bowler = req.bowler or scoreboard["bowler"]
    description = req.description or _DESCRIPTIONS[desc_key][0]

    return NormalizedDelivery(
        event_type=et,
        is_legal=is_legal,
        runs_batter=runs_batter,
        runs_extra=runs_extra,
        runs_total=runs_batter + runs_extra,
        extra_type=extra_type,
        is_wicket=is_wicket,
        wicket_kind=wicket_kind,
        batter=batter,
        bowler=bowler,
        description=description,
    )


def apply_delivery_to_scoreboard(
    *,
    scoreboard: dict[str, Any],
    delivery: NormalizedDelivery,
    batting_code: str,
    bowling_code: str,
    max_overs: int = DEFAULT_MAX_OVERS,
) -> DeliveryApplicationResult:
    """Apply a normalized delivery and compute exact ball metadata & updated scoreboard."""
    current_legal_balls = int(scoreboard["legal_balls"])
    over = (current_legal_balls // 6) + 1
    ball_in_over = (current_legal_balls % 6) + 1
    delivery_attempt = int(scoreboard.get("delivery_attempt_in_over", 0)) + 1

    base_label = f"{over - 1}.{ball_in_over}"
    if not delivery.is_legal and delivery.extra_type in _EXTRA_SUFFIX:
        over_ball_label = f"{base_label} ({_EXTRA_SUFFIX[delivery.extra_type]})"
    elif delivery.is_wicket:
        over_ball_label = f"{base_label} (W)"
    else:
        over_ball_label = base_label

    next_sb = deepcopy(scoreboard)
    next_sb.setdefault(
        "extras_breakdown",
        {"wides": 0, "no_balls": 0, "byes": 0, "leg_byes": 0},
    )

    new_runs = int(next_sb["runs"]) + delivery.runs_total
    new_runs_batter = int(next_sb.get("runs_batter", 0)) + delivery.runs_batter
    new_extras = int(next_sb.get("extras", 0)) + delivery.runs_extra
    new_wickets = int(next_sb["wickets"]) + (1 if delivery.is_wicket else 0)
    new_legal_balls = current_legal_balls + (1 if delivery.is_legal else 0)

    next_sb["runs"] = new_runs
    next_sb["runs_batter"] = new_runs_batter
    next_sb["extras"] = new_extras
    next_sb["wickets"] = new_wickets
    next_sb["legal_balls"] = new_legal_balls
    next_sb["overs_display"] = compute_overs_display(new_legal_balls)
    next_sb["run_rate"] = compute_run_rate(new_runs, new_legal_balls)

    if delivery.extra_type == "wide":
        next_sb["extras_breakdown"]["wides"] += delivery.runs_extra
    elif delivery.extra_type == "no_ball":
        next_sb["extras_breakdown"]["no_balls"] += delivery.runs_extra
    elif delivery.extra_type == "bye":
        next_sb["extras_breakdown"]["byes"] += delivery.runs_extra
    elif delivery.extra_type == "leg_bye":
        next_sb["extras_breakdown"]["leg_byes"] += delivery.runs_extra

    if delivery.runs_batter == 4:
        next_sb["fours"] = int(next_sb.get("fours", 0)) + 1
    elif delivery.runs_batter == 6:
        next_sb["sixes"] = int(next_sb.get("sixes", 0)) + 1

    # Snapshot reflects cumulative state right after this delivery (before rollover reset).
    completed_over_num = (new_legal_balls // 6) + 1
    snapshot_over = over if (delivery.is_legal and ball_in_over == 6) else completed_over_num
    snapshot = {
        "runs": new_runs,
        "runs_batter": new_runs_batter,
        "wickets": new_wickets,
        "legal_balls": new_legal_balls,
        "overs_display": next_sb["overs_display"],
        "run_rate": next_sb["run_rate"],
        "extras": new_extras,
        "current_over": snapshot_over,
    }

    # Rotate strike based on physical runs crossed between wickets
    if delivery.extra_type in ("wide", "no_ball"):
        crossed_runs = delivery.runs_batter + max(0, delivery.runs_extra - 1)
    else:
        crossed_runs = delivery.runs_total
    if crossed_runs % 2 == 1:
        next_sb["striker"], next_sb["non_striker"] = next_sb["non_striker"], next_sb["striker"]

    # Bring in next batter on wicket if wickets < ALL_OUT_WICKETS
    batters = get_lineup(batting_code)["batters"]
    if delivery.is_wicket and new_wickets < ALL_OUT_WICKETS:
        idx = int(next_sb.get("next_batter_index", 2))
        if idx < len(batters):
            next_sb["striker"] = batters[idx]
            next_sb["next_batter_index"] = idx + 1

    # Update over progression and rotate strike & bowler after 6th legal delivery
    if delivery.is_legal and ball_in_over == 6:
        next_sb["current_over"] = over + 1
        next_sb["next_ball_in_over"] = 1
        next_sb["delivery_attempt_in_over"] = 0
        next_sb["striker"], next_sb["non_striker"] = next_sb["non_striker"], next_sb["striker"]
        bowlers = get_lineup(bowling_code)["bowlers"]
        next_bowler_idx = (int(next_sb.get("bowler_index", 0)) + 1) % len(bowlers)
        next_sb["bowler_index"] = next_bowler_idx
        next_sb["bowler"] = bowlers[next_bowler_idx]
    else:
        next_sb["current_over"] = over
        next_sb["next_ball_in_over"] = (new_legal_balls % 6) + 1
        next_sb["delivery_attempt_in_over"] = delivery_attempt

    next_sb["last_ball_summary"] = build_summary_label(delivery)

    innings_completed = False
    completion_reason: str | None = None
    if new_wickets >= ALL_OUT_WICKETS:
        innings_completed = True
        completion_reason = "all_out"
    elif new_legal_balls >= max_overs * 6:
        innings_completed = True
        completion_reason = "overs_completed"

    ball_fields: dict[str, Any] = {
        "over": over,
        "ball_in_over": ball_in_over,
        "delivery_attempt": delivery_attempt,
        "over_ball_label": over_ball_label,
        "is_legal": delivery.is_legal,
        "event_type": delivery.event_type,
        "runs_batter": delivery.runs_batter,
        "runs_extra": delivery.runs_extra,
        "runs_total": delivery.runs_total,
        "extra_type": delivery.extra_type,
        "is_wicket": delivery.is_wicket,
        "wicket_kind": delivery.wicket_kind,
        "batter": delivery.batter,
        "bowler": delivery.bowler,
        "description": delivery.description,
        "scoreboard_snapshot": snapshot,
    }

    return DeliveryApplicationResult(
        ball_fields=ball_fields,
        scoreboard_snapshot=snapshot,
        next_scoreboard=next_sb,
        innings_completed=innings_completed,
        completion_reason=completion_reason,
    )
