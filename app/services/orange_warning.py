"""The optional ORANGE early-warning level: "Помаранчевий рівень — загроза наближається".

An INFORMATIONAL early warning computed on the phone from threats the server already parsed. It is not an official
air-raid alert, it never changes a red alert or the oblast risk score, and it adds no server or parser behaviour:
it only reads :class:`~app.models.movement_models.ThreatMovement` objects (the server's origin/target coordinates,
``target_status``, timestamps). The full rules are in ``docs/ORANGE_WARNINGS.md``; the short version:

* Evidence is ONLY what the report itself resolved to a map point: the place a threat was last reported at
  (``origin_point``) and the place it was reported heading to (``destination_point``). Nothing is inferred from
  vague text, from an oblast-wide report, or from a trajectory (history points carry no timestamps).
* Four warning kinds, most specific first: moving toward the district, near the district, moving toward the
  oblast, near the oblast. "Moving toward" needs a stated target (or a stated route) that lands in / crosses the
  unit AND does not lead away from it; "near" needs a fresh reported position within a configurable distance.
* A threat with insufficient evidence is shown as UNCONFIRMED, never as a warning.
* One notification per threat and unit; a repeat only when the kind escalates or the stated direction changes
  (after a short cooldown); a swarm of threats toward the same unit is coalesced by a per-unit cooldown.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from enum import Enum, IntEnum
from typing import Iterable, Optional

from app.models.alert_models import Region
from app.models.movement_models import ThreatMovement
from app.models.orange_prefs import OrangePrefs
from app.services import district_geo as geo
from app.services.danger_levels import orange_text
from app.services.district_geo import DistrictRef, Placement

# --------------------------------------------------------------------------------------------- wording (uk)

TITLE_UK = "Помаранчевий рівень — загроза наближається"
DISCLAIMER_UK = "Це інформаційне попередження, а не офіційна повітряна тривога."


class OrangeKind(str, Enum):
    """The four warning kinds, with their wording. Order of ``rank`` = urgency/specificity."""

    NEARBY_OBLAST = "nearby_oblast"
    TOWARD_OBLAST = "toward_oblast"
    NEARBY_DISTRICT = "nearby_district"
    TOWARD_DISTRICT = "toward_district"

    @property
    def rank(self) -> int:
        return {"nearby_oblast": 1, "toward_oblast": 2, "nearby_district": 3, "toward_district": 4}[self.value]

    @property
    def pref_name(self) -> str:
        """Which of the three user switches controls this kind (``nearby`` covers both nearby kinds)."""
        return {"nearby_oblast": "nearby", "nearby_district": "nearby",
                "toward_district": "toward_district", "toward_oblast": "toward_oblast"}[self.value]

    @property
    def text_uk(self) -> str:
        return {
            "nearby_district": "Увага! Повітряну загрозу виявлено поблизу вашого району.",
            "toward_district": "Увага! Повітряна загроза рухається в бік вашого району.",
            "nearby_oblast": "Увага! Повітряну загрозу виявлено поблизу вашої області.",
            "toward_oblast": "Увага! Повітряна загроза рухається в бік вашої області.",
        }[self.value]

    @property
    def label_uk(self) -> str:
        return {
            "nearby_district": "Поблизу району",
            "toward_district": "Рухається в бік району",
            "nearby_oblast": "Поблизу області",
            "toward_oblast": "Рухається в бік області",
        }[self.value]


UNCONFIRMED_UK = "Не підтверджено"
_UNCONFIRMED_REASONS = {
    "inactive": "загрозу знищено або вона завершена",
    "no_position": "місце, де помічено загрозу, не визначено",
    "stale": "дані про місце застарілі",
    "bad_time": "час повідомлення недостовірний",
    "vague_target": "ціль не розпізнано, неоднозначна або вказана лише областю",
    "unknown": "недостатньо геоданих",
}


# --------------------------------------------------------------------------------------------- configuration

@dataclass(frozen=True, slots=True)
class OrangeConfig:
    """Geographic thresholds and timings. All distances in km, all times in minutes/seconds, all configurable."""

    #: "Near the district": reported position inside it or within this distance of its boundary.
    nearby_district_km: float = 15.0
    #: "Near the oblast": reported position inside it or within this distance of its boundary.
    nearby_oblast_km: float = 30.0
    #: A stated origin -> target line counts as "toward" a unit if it comes within this distance of it.
    route_corridor_km: float = 8.0
    #: A reported position older than this is stale: it can no longer support a "nearby" warning.
    max_position_age_min: float = 20.0
    #: A stated route older than this no longer supports a "toward" warning.
    max_route_age_min: float = 30.0
    #: Do not warn "toward" for a threat whose last reported position is farther than this from the unit.
    toward_max_distance_km: float = 150.0
    #: Also accept direction-only reports ("у напрямку X", ``target_status == "heading"``) as a route.
    accept_heading_routes: bool = True
    #: A report timestamped more than this far in the future is not trusted.
    max_future_skew_min: float = 5.0
    #: Successive reported positions must differ this much (km) in distance to count as closing / receding.
    trend_margin_km: float = 2.0
    #: Same kind for the same unit from a DIFFERENT threat is coalesced for this long.
    cooldown_s: float = 180.0
    #: The same threat changed its stated direction: warn again, but not more often than this.
    direction_change_cooldown_s: float = 60.0
    #: A threat that stopped matching is forgotten after this long, so a later return warns again.
    rearm_s: float = 600.0


# --------------------------------------------------------------------------------------------- attribution

class Reliability(IntEnum):
    """How much a report's TARGET can be trusted as a route."""

    NONE = 0
    REGION = 1      # only an oblast was named: enough for an oblast-level "toward", never for a district
    STATED = 2      # a resolved place named as a direction (``heading``) or by an older server (no status)
    EXPLICIT = 3    # a target stated and resolved


_STATUS_RELIABILITY = {"explicit": Reliability.EXPLICIT, "heading": Reliability.STATED, "region": Reliability.REGION}


def route_reliability(movement: ThreatMovement) -> Reliability:
    """Reliability of the movement's target. Ambiguous / unrecognised / waypoint-only targets are ``NONE``."""
    status = movement.target_status
    if status == "not_stated":
        # An older server sends no status; a resolved destination point was still explicitly named in the text.
        return Reliability.STATED if movement.destination_point is not None else Reliability.NONE
    if status == "region":
        return Reliability.REGION if movement.destination_region is not None else Reliability.NONE
    rel = _STATUS_RELIABILITY.get(status, Reliability.NONE)
    if rel >= Reliability.STATED and movement.destination_point is None:
        return Reliability.NONE
    return rel


def age_minutes(now: datetime, stamp: datetime) -> Optional[float]:
    """Minutes since ``stamp``; ``None`` if the two cannot be compared. A future stamp gives a negative age.

    A naive ``now`` is taken to be in the zone of an aware ``stamp`` (and vice versa): the server and the phone
    both stamp in local time, and a wrong guess shows up as a large offset that ``assess`` rejects as untrusted.
    """
    try:
        reference = now.astimezone(stamp.tzinfo) if (stamp.tzinfo is not None and now.tzinfo is not None) else \
            now.replace(tzinfo=stamp.tzinfo)
        return (reference - stamp).total_seconds() / 60.0
    except (TypeError, ValueError, OverflowError, AttributeError):
        return None


@dataclass(frozen=True, slots=True)
class GeoAssessment:
    """What can honestly be said about where a threat is and where it is heading."""

    movement_id: str
    #: ``True`` if there is a fresh reported position or a usable stated route; ``False`` = UNCONFIRMED.
    confirmed: bool
    position: Optional[Placement]
    position_fresh: bool
    route: Reliability
    route_fresh: bool
    reason: str = ""

    @property
    def label_uk(self) -> str:
        """One line for the UI: where the threat is placed, or why it is unconfirmed."""
        if not self.confirmed:
            return f"{UNCONFIRMED_UK}: {_UNCONFIRMED_REASONS.get(self.reason, _UNCONFIRMED_REASONS['unknown'])}"
        parts: list[str] = []
        if self.position is not None and self.position_fresh:
            if self.position.district is not None:
                parts.append(f"Позиція: {self.position.district.label_uk}"
                             + (" (біля межі, неточно)" if self.position.near_border else ""))
            elif self.position.region is not None:
                parts.append(f"Позиція: {self.position.region.value} (район не визначено)")
        if self.route >= Reliability.STATED and self.route_fresh:
            parts.append("Маршрут: ціль вказано")
        elif self.route == Reliability.REGION and self.route_fresh:
            parts.append("Ціль: лише область")
        return " · ".join(parts) or UNCONFIRMED_UK


def assess(movement: ThreatMovement, now: datetime, config: OrangeConfig = OrangeConfig()) -> GeoAssessment:
    """Decide how much geographic evidence ``movement`` carries (no scope, no preferences involved)."""
    if movement.destroyed_at is not None:
        return GeoAssessment(movement.id, False, None, False, Reliability.NONE, False, "inactive")
    age = age_minutes(now, movement.received_at)
    if age is None or age < -config.max_future_skew_min:
        return GeoAssessment(movement.id, False, None, False, Reliability.NONE, False, "bad_time")
    age = max(0.0, age)
    placement = geo.locate(movement.origin_point) if movement.origin_point is not None else None
    position_fresh = placement is not None and age <= config.max_position_age_min
    route = route_reliability(movement)
    route_fresh = route != Reliability.NONE and age <= config.max_route_age_min
    if position_fresh or route_fresh:
        return GeoAssessment(movement.id, True, placement, position_fresh, route, route_fresh)
    if placement is not None:
        reason = "stale"
    elif movement.target_status in ("ambiguous", "unrecognized", "waypoint_only", "region") or \
            movement.destination_point is None and (movement.destination_name or movement.target_text):
        reason = "vague_target"
    elif route != Reliability.NONE:
        reason = "stale"
    else:
        reason = "no_position"
    return GeoAssessment(movement.id, False, placement, False, route, False, reason)


# --------------------------------------------------------------------------------------------- matching

@dataclass(frozen=True, slots=True)
class OrangeMatch:
    """A threat that qualifies for one warning kind, with a signature that changes when its direction changes."""

    kind: OrangeKind
    signature: str


def _destination_signature(movement: ThreatMovement) -> str:
    place = movement.destination_settlement or movement.destination_name or movement.target_text
    if movement.destination_point is not None:
        x, y = movement.destination_point
        return f"{place or ''}@{round(x)},{round(y)}"
    return f"{place or ''}@{movement.destination_region.value if movement.destination_region else '-'}"


def _heads_toward(movement: ThreatMovement, rings: geo.Rings, config: OrangeConfig) -> bool:
    """True if the STATED route (origin -> target) lands in or passes near ``rings`` without leading away from it."""
    dest = movement.destination_point
    if dest is None:
        return False
    origin = movement.origin_point
    if geo.inside(dest, rings):
        route_ok = True
    elif origin is not None:
        near = geo.segment_distance_to_rings_km(origin, dest, rings, config.route_corridor_km + 1.0)
        if near > config.route_corridor_km:
            return False
        # "Not leading away": the target end must be at least as close to the unit as the position end.
        route_ok = geo.distance_to_rings_km(dest, rings) <= geo.distance_to_rings_km(origin, rings) + 1.0
    else:
        route_ok = False
    if not route_ok:
        return False
    if origin is not None and geo.distance_to_rings_km(origin, rings, config.toward_max_distance_km) > config.toward_max_distance_km:
        return False
    return True


def _min_route(config: OrangeConfig) -> Reliability:
    return Reliability.STATED if config.accept_heading_routes else Reliability.EXPLICIT


def _trend(movement: ThreatMovement, rings: geo.Rings, config: OrangeConfig) -> int:
    """+1 closing, -1 receding, 0 unknown: from the last two DIFFERENT reported positions only."""
    origin = movement.origin_point
    if origin is None:
        return 0
    previous = next((p for p in reversed(movement.position_history) if p != origin), None)
    if previous is None:
        return 0
    change = geo.geodesic_distance_km(previous, rings) - geo.geodesic_distance_km(origin, rings)
    if change > config.trend_margin_km:
        return 1
    return -1 if change < -config.trend_margin_km else 0


def _thresholded_matches(
    movement: ThreatMovement, rings: geo.Rings, config: OrangeConfig, limit_km: int, legacy_km: float,
    route_ok: bool, toward: OrangeKind, nearby: OrangeKind, toward_sig: str, nearby_sig: str,
) -> list[OrangeMatch]:
    """The rules for a user-chosen distance, for a threat with a FRESH reported position.

    A stated route decides the direction when there is one; otherwise the last two reported positions do. No
    direction data means no "approaching" claim: only the unchanged "nearby" notice within its standard radius.
    """
    origin, dest = movement.origin_point, movement.destination_point
    distance = geo.geodesic_distance_km(origin, rings)
    if distance <= 0.0:                                   # already inside: active, whatever the direction
        found = [OrangeMatch(nearby, nearby_sig)]
        if route_ok and _heads_toward(movement, rings, config):
            found.append(OrangeMatch(toward, toward_sig))
        return found
    if distance > limit_km:
        return []
    if route_ok and dest is not None:
        crosses = geo.segment_distance_to_rings_km(origin, dest, rings, 0.5) <= 0.0
        approaching = crosses or _heads_toward(movement, rings, config)
        receding = not approaching and \
            geo.geodesic_distance_km(dest, rings) > distance + config.trend_margin_km
    else:
        trend = _trend(movement, rings, config)
        approaching, receding = trend > 0, trend < 0
    if receding:
        return []
    found = [OrangeMatch(toward, toward_sig)] if approaching else []
    if distance <= legacy_km:
        found.append(OrangeMatch(nearby, nearby_sig))
    return found


def matches_for_scope(
    movement: ThreatMovement,
    assessment: GeoAssessment,
    oblast: Optional[Region],
    district: Optional[DistrictRef],
    config: OrangeConfig = OrangeConfig(),
    distance_km: int = 0,
) -> list[OrangeMatch]:
    """Every warning kind ``movement`` qualifies for against the user's district / oblast (may be empty)."""
    if not assessment.confirmed:
        return []
    found: list[OrangeMatch] = []
    origin = movement.origin_point
    unit_rings = geo.rings_of(district) if district is not None else []
    oblast_rings = geo.region_rings(oblast) if oblast is not None else []
    route_ok = assessment.route_fresh and assessment.route >= _min_route(config)
    sig = _destination_signature(movement)

    # A chosen distance applies only where it can be measured: a fresh reported position. Destination-only,
    # region-only and stale-position reports keep the standard rules below.
    if distance_km and origin is not None and assessment.position_fresh:
        if district is not None and unit_rings:
            found += _thresholded_matches(
                movement, unit_rings, config, distance_km, config.nearby_district_km, route_ok,
                OrangeKind.TOWARD_DISTRICT, OrangeKind.NEARBY_DISTRICT, sig, f"pos:{district.key}")
        if oblast is not None and oblast_rings:
            found += _thresholded_matches(
                movement, oblast_rings, config, distance_km, config.nearby_oblast_km, route_ok,
                OrangeKind.TOWARD_OBLAST, OrangeKind.NEARBY_OBLAST, sig, f"pos:{oblast.value}")
        return found

    if district is not None and unit_rings:
        if route_ok and _heads_toward(movement, unit_rings, config):
            found.append(OrangeMatch(OrangeKind.TOWARD_DISTRICT, sig))
        if assessment.position_fresh and origin is not None and \
                geo.distance_to_rings_km(origin, unit_rings, config.nearby_district_km) <= config.nearby_district_km:
            found.append(OrangeMatch(OrangeKind.NEARBY_DISTRICT, f"pos:{district.key}"))
    if oblast is not None and oblast_rings:
        oblast_route = (route_ok and _heads_toward(movement, oblast_rings, config)) or (
            assessment.route_fresh and assessment.route == Reliability.REGION and movement.destination_region == oblast)
        if oblast_route:
            found.append(OrangeMatch(OrangeKind.TOWARD_OBLAST, sig))
        if assessment.position_fresh and origin is not None and \
                geo.distance_to_rings_km(origin, oblast_rings, config.nearby_oblast_km) <= config.nearby_oblast_km:
            found.append(OrangeMatch(OrangeKind.NEARBY_OBLAST, f"pos:{oblast.value}"))
    return found


# --------------------------------------------------------------------------------------------- the engine

@dataclass(frozen=True, slots=True)
class OrangeNotice:
    """One notification to deliver now."""

    kind: OrangeKind
    threat_id: str
    scope: str
    text_uk: str
    detail_uk: str
    #: What is spoken when it differs from ``text_uk`` ("" = speak ``text_uk``).
    voice_uk: str = ""


@dataclass(frozen=True, slots=True)
class Channels:
    """Which delivery channels the user allows for a notice."""

    push: bool
    sound: bool
    voice: bool

    @property
    def any(self) -> bool:
        return self.push or self.sound or self.voice


def channels_for(prefs: OrangePrefs) -> Channels:
    return Channels(push=prefs.push, sound=prefs.sound, voice=prefs.voice)


@dataclass(frozen=True, slots=True)
class DistrictOrangeState:
    """The Orange state of ONE district. Independent of the oblast risk score and of every other district."""

    district: DistrictRef
    #: ``"toward"`` (a stated route lands in / crosses it) outranks ``"nearby"`` (a fresh position is close).
    level: str
    threat_ids: tuple[str, ...]


@dataclass(slots=True)
class OrangeResult:
    notices: list[OrangeNotice] = field(default_factory=list)
    #: Warnings that currently apply (new or already announced): what the Home banner shows.
    active: list[tuple[OrangeKind, str]] = field(default_factory=list)
    district_states: dict[DistrictRef, DistrictOrangeState] = field(default_factory=dict)
    assessments: dict[str, GeoAssessment] = field(default_factory=dict)

    @property
    def banner_text(self) -> str:
        """Home banner: the most urgent active warning (empty when none)."""
        if not self.active:
            return ""
        top = max(self.active, key=lambda item: item[0].rank)
        extra = f" (+{len(self.active) - 1})" if len(self.active) > 1 else ""
        return f"{TITLE_UK}: {top[0].text_uk.removeprefix('Увага! ')}{extra}"


#: A reported position this close to a district border (km) is ambiguous (simplified polygons): both sides show.
_MAP_BORDER_MARGIN_KM = 3.0


@dataclass(slots=True)
class _Sent:
    kind: OrangeKind
    signature: str
    at: datetime
    last_seen: datetime


class OrangeEngine:
    """Evaluates threats against the user's district/oblast and decides what to announce.

    Stateful only for de-duplication (what was announced, when). Pure geometry lives in ``district_geo``.
    """

    def __init__(self, config: OrangeConfig = OrangeConfig()) -> None:
        self.config = config
        self._sent: dict[tuple[str, str], _Sent] = {}
        self._unit_last: dict[tuple[str, OrangeKind], datetime] = {}

    def reset(self) -> None:
        """Forget everything announced (Orange switched off, or the district changed)."""
        self._sent.clear()
        self._unit_last.clear()

    @staticmethod
    def scope_of(
        prefs: OrangePrefs, primary_oblast: Optional[Region], watched: Iterable[Region] = ()
    ) -> tuple[list[Region], list[DistrictRef]]:
        """The (oblasts, districts) the user is warned about.

        Oblasts: every selected notification oblast, plus the oblast of the user's own district. Districts: the
        user's own and every other selected one. With nothing selected at all: the primary oblast.
        """
        districts = [u for u in map(geo.district_from_key, prefs.all_district_keys) if u is not None]
        oblasts = set(watched)
        own = geo.district_from_key(prefs.district_key)
        if own is not None:
            oblasts.add(own.region)
        if not oblasts and not districts and primary_oblast is not None:
            oblasts.add(primary_oblast)
        return [r for r in Region if r in oblasts], districts

    def evaluate(
        self,
        movements: Iterable[ThreatMovement],
        prefs: OrangePrefs,
        primary_oblast: Optional[Region],
        now: Optional[datetime] = None,
        watched: Iterable[Region] = (),
    ) -> OrangeResult:
        """One evaluation pass over the current threats. Returns notices to deliver now plus the standing picture.

        At most ONE notice per threat per pass, however many selected places it matches.
        """
        now = now or datetime.now()
        result = OrangeResult()
        if not prefs.enabled:
            self.reset()
            return result
        oblasts, districts = self.scope_of(prefs, primary_oblast, watched)
        units = [(d.key, d.region, d) for d in districts] + [(r.value, r, None) for r in oblasts]
        # With a chosen distance a selected district replaces its oblast, for threats whose distance can be measured.
        narrowed = {d.region for d in districts} if prefs.distance_km else set()
        enabled = set(prefs.active_kinds)
        live = list(movements)
        seen_pairs: set[tuple[str, str]] = set()

        for movement in live:
            assessment = assess(movement, now, self.config)
            result.assessments[movement.id] = assessment
            if not assessment.confirmed:
                continue
            self._add_district_states(result, movement, assessment)
            hits: list[tuple[str, Region, Optional[DistrictRef], OrangeMatch]] = []
            measurable = movement.origin_point is not None and assessment.position_fresh
            for key, region, district in units:
                if district is None and region in narrowed and measurable:
                    continue
                candidates = [m for m in matches_for_scope(
                    movement, assessment, None if district else region, district, self.config, prefs.distance_km)
                    if m.kind.pref_name in enabled]
                if candidates:
                    hits.append((key, region, district, max(candidates, key=lambda m: m.kind.rank)))
            if not hits:
                continue
            if prefs.distance_km:
                self._mark_matched_districts(result, movement.id, hits)
            result.active.append((max((h[3] for h in hits), key=lambda m: m.kind.rank).kind, movement.id))

            # An oblast is not news when this threat was already announced for a district inside it.
            told = {d.region for d in districts if (movement.id, d.key) in self._sent}
            fresh = [h for h in hits
                     if not (h[2] is None and h[1] in told)
                     and self._should_announce((movement.id, h[0]), h[0], h[3], now)]
            if fresh:
                notice = self._notice(movement.id, fresh)
                if notice.kind is OrangeKind.TOWARD_DISTRICT:      # the only kind for which "your district" is true
                    stated = ""
                    if assessment.route >= Reliability.STATED:
                        stated = movement.destination_settlement or ""   # the resolved name, never raw message text
                    notice = replace(notice, voice_uk=orange_text(destination=stated))
                result.notices.append(notice)
            announced = {h[0] for h in fresh}
            for key, _, _, match in hits:
                pair = (movement.id, key)
                seen_pairs.add(pair)
                record = self._sent.get(pair)
                if key in announced:
                    self._sent[pair] = _Sent(match.kind, match.signature, now, now)
                    self._unit_last[(key, match.kind)] = now
                elif record is not None:
                    record.last_seen = now
                else:
                    # Covered by another notice or held back by the per-unit cooldown: no delayed copy later.
                    self._sent[pair] = _Sent(match.kind, match.signature, now, now)

        self._forget_stale(seen_pairs, now)
        return result

    @staticmethod
    def _mark_matched_districts(result: OrangeResult, threat_id: str, hits: list) -> None:
        """Paint every selected district that has a warning, even when the threat is still outside it."""
        for _, _, district, match in hits:
            if district is None:
                continue
            level = "toward" if match.kind is OrangeKind.TOWARD_DISTRICT else "nearby"
            previous = result.district_states.get(district)
            ids = previous.threat_ids if previous else ()
            if threat_id not in ids:
                ids += (threat_id,)
            if previous and previous.level == "toward":
                level = "toward"
            result.district_states[district] = DistrictOrangeState(district, level, ids)

    @staticmethod
    def _notice(threat_id: str, fresh: list) -> OrangeNotice:
        """One message for everything new about a threat: the most urgent kind and the places it applies to."""
        kind = max((h[3] for h in fresh), key=lambda m: m.kind.rank).kind
        with_district = {h[1] for h in fresh if h[2] is not None}
        shown = [h for h in fresh if h[2] is not None or h[1] not in with_district]
        shown.sort(key=lambda h: -h[3].kind.rank)
        labels = [h[2].label_uk if h[2] is not None else h[1].value for h in shown]
        extra = f" та ще {len(labels) - 3}" if len(labels) > 3 else ""
        return OrangeNotice(kind=kind, threat_id=threat_id, scope=shown[0][0], text_uk=kind.text_uk,
                            detail_uk=f"{', '.join(labels[:3])}{extra}. {DISCLAIMER_UK}")

    # -- de-duplication ---------------------------------------------------

    def _should_announce(self, pair: tuple[str, str], scope_key: str, match: OrangeMatch, now: datetime) -> bool:
        """Announce a threat/unit pair only when it is new, escalated, or changed its stated direction.

        * new pair: yes, unless ANOTHER threat announced the same kind for this unit within ``cooldown_s`` (then it
          is recorded as covered by that notice: a swarm produces one message, not one per threat);
        * higher kind than announced (nearby -> toward, oblast -> district): always;
        * lower kind (it moved on, e.g. "toward the district" -> "near the district"): never, it is not news;
        * same kind and same signature: never (duplicate);
        * same kind, new stated target (direction changed): yes, but not within ``direction_change_cooldown_s``.
        """
        record = self._sent.get(pair)
        if record is None:
            last_same_kind = self._unit_last.get((scope_key, match.kind))
            return last_same_kind is None or (now - last_same_kind).total_seconds() >= self.config.cooldown_s
        if match.kind.rank > record.kind.rank:
            return True
        if match.kind.rank < record.kind.rank or match.signature == record.signature:
            return False
        return (now - record.at).total_seconds() >= self.config.direction_change_cooldown_s

    def _forget_stale(self, seen: set[tuple[str, str]], now: datetime) -> None:
        for pair in [p for p, rec in self._sent.items()
                     if p not in seen and (now - rec.last_seen).total_seconds() >= self.config.rearm_s]:
            del self._sent[pair]

    # -- per-district state (map) ----------------------------------------------

    def _add_district_states(self, result: OrangeResult, movement: ThreatMovement, assessment: GeoAssessment) -> None:
        """Mark the districts this threat has direct GEOGRAPHIC evidence for (the map layer). Region-only reports mark nothing.

        This is deliberately TIGHTER than the notification rules in ``matches_for_scope``. Notifications may warn
        about a district up to 15 km away (nearby) or 8 km off the route (corridor); painting those on the map
        coloured neighbouring districts (and the whole picture of an oblast) for a threat that is still inside
        one raion. The map therefore shows only:

        * ``toward``: the district the stated route ENDS in or actually CROSSES (route reliable and fresh);
        * ``nearby``: the district the threat's last reported position is INSIDE, or within
          ``_MAP_BORDER_MARGIN_KM`` of (the polygons are simplified by ~1-2 km, so a position that close to a
          border is genuinely ambiguous and both sides are shown; anything farther is not guessed).
        """
        cfg = self.config
        origin = movement.origin_point
        dest = movement.destination_point
        route_ok = assessment.route_fresh and assessment.route >= _min_route(cfg) and dest is not None
        for unit in geo.all_districts():
            rings = geo.rings_of(unit)
            if not rings:
                continue
            level = ""
            if route_ok:
                lands = geo.inside(dest, rings)
                crosses = origin is not None and geo.segment_distance_to_rings_km(origin, dest, rings, 0.5) <= 0.0
                within_reach = origin is None or \
                    geo.distance_to_rings_km(origin, rings, cfg.toward_max_distance_km) <= cfg.toward_max_distance_km
                if (lands or crosses) and within_reach:
                    level = "toward"
            if not level and assessment.position_fresh and origin is not None and \
                    geo.distance_to_rings_km(origin, rings, _MAP_BORDER_MARGIN_KM) <= _MAP_BORDER_MARGIN_KM:
                level = "nearby"
            if not level:
                continue
            previous = result.district_states.get(unit)
            ids = (previous.threat_ids if previous else ()) + (movement.id,)
            top = "toward" if "toward" in (level, previous.level if previous else "") else "nearby"
            result.district_states[unit] = DistrictOrangeState(unit, top, ids)
