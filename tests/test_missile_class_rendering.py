"""Missile severity colour on the movement map (MiG-31K / Kinzhal / ballistic wording)."""
from __future__ import annotations

from datetime import datetime

from app.models.movement_models import ThreatMovement, ThreatType
from app.ui.components.movement_map import _icon_geometry
from app.ui.icon_assets import ICON_BALLISTIC_MISSILE, ICON_CRUISE_MISSILE, icon_for_movement, missile_subtype
from app.ui.theme import colors as theme

MASSIVE = "Масований ракетний удар! Зліт МіГ-31К. Пуски 'Кинджалів'. Балістичні ракети у напрямку Києва."


def _missile(text="t", **kw) -> ThreatMovement:
    now = datetime.now()
    return ThreatMovement(id="m", threat_type=ThreatType.MISSILE, channel_username="@c", received_at=now,
                          text=text, first_seen_at=now, **kw)


def test_server_ballistic_class_is_red_even_without_keywords():
    m = _missile(missile_class="ballistic")                 # payload from the server: no matched_keywords at all
    assert missile_subtype(m) == "ballistic"
    assert icon_for_movement(m) == ICON_BALLISTIC_MISSILE
    assert _icon_geometry(m)[0] == theme.THREAT_ICON_BALLISTIC


def test_older_server_massive_strike_text_is_recognised_as_ballistic():
    m = _missile(MASSIVE)                                    # no missile_class sent: read the stated stems
    assert missile_subtype(m) == "ballistic"
    assert _icon_geometry(m)[0] == theme.THREAT_ICON_BALLISTIC


def test_balistichni_alone_is_ballistic_the_old_keyword_list_missed_it():
    assert missile_subtype(_missile("Балістичні ракети у напрямку Києва")) == "ballistic"


def test_generic_missile_is_never_guessed_as_ballistic():
    assert missile_subtype(_missile("Ракети курсом на Київ")) == "unknown"
    assert missile_subtype(_missile("Ракети", missile_class="unknown")) == "unknown"


def test_cruise_stays_cruise_and_ballistic_is_not_downgraded_by_a_later_vague_text():
    assert icon_for_movement(_missile(missile_class="cruise")) == ICON_CRUISE_MISSILE
    # the server keeps the most severe class named in the original or the newest message, and sends that
    assert missile_subtype(_missile("Ракети на Київ", missile_class="ballistic")) == "ballistic"
