"""Home screen: restored original layout + numbers that stay inside their containers at any phone width.

These are structural/unit tests on the real Flet control trees and on the pure sizing functions. They check that the
width budget adds up (clock + tiles <= card width; every number's estimated width <= its tile). They do NOT prove
how a particular Android device draws the result: the width estimate is a deliberately pessimistic model of Roboto,
not a measurement.
"""
from __future__ import annotations

import dataclasses
from datetime import datetime

import flet as ft
import pytest

from app.models.alert_models import RiskLevel
from app.models.ui_prefs import ELEMENT_SIZE_RANGE, UiPrefs
from app.ui.components import home_layout as hl
from app.ui.components.stats_panel import StatsPanel
from app.ui.components.statistics_panel import StatisticsPanel
from app.ui.components.threat_card import ThreatCard
from app.ui.fit_text import MIN_FIT_PX, estimated_width, fit_font_size, longest_word
from app.ui.views.overview_view import OverviewView

from .test_home_statistics_and_risk import _service, _state

WIDTHS = [300, 320, 360, 393, 411, 430, 480, 600]


# ============================================================ the sizing helper

@pytest.mark.parametrize("text", ["0", "0%", "100%", "17:46:48", "1234567", "Активна загроза", "Потенційна"])
@pytest.mark.parametrize("max_width", [20, 40, 70, 120, 400])
@pytest.mark.parametrize("preferred", [10, 22, 30, 38])
@pytest.mark.parametrize("weight", ["regular", "bold", "heavy"])
def test_fit_font_size_never_exceeds_the_room_unless_already_at_the_minimum(text, max_width, preferred, weight):
    size = fit_font_size(text, max_width, preferred, weight=weight)
    assert MIN_FIT_PX <= size <= max(preferred, MIN_FIT_PX)
    if size > MIN_FIT_PX:
        assert estimated_width(text, size, weight=weight) <= max_width + 1e-6
    if estimated_width(text, preferred, weight=weight) <= max_width:
        assert size == preferred                                       # fits already: the design size is kept


def test_fit_font_size_degenerate_inputs_do_not_raise():
    for width in (0, -5, float("inf"), float("nan")):
        assert fit_font_size("100%", width, 26) >= 0
    assert fit_font_size("", 50, 26) == 26
    assert longest_word("Активна загроза") == "Активна" and longest_word("") == ""


# ============================================================ status card budget

@pytest.mark.parametrize("page_width", WIDTHS)
@pytest.mark.parametrize("text_percent", [85, 100, 120])
@pytest.mark.parametrize("element_percent", [90, 100, 120])
def test_status_card_row_fits_the_card_at_every_phone_width_and_text_size(page_width, text_percent, element_percent):
    inner = hl.card_inner_width(page_width, hl.STATUS_CARD_PADDING)
    m = hl.status_card_metrics(inner, text_percent=text_percent, element_percent=element_percent)
    assert m.required_width <= inner + 0.5                             # clock + gap + both columns + gap fit
    assert m.tile_w + hl.COLUMN_EXTRA == pytest.approx(m.column_w, abs=0.11)
    # The longest value the tile can show fits inside it (estimated), even at the largest text size.
    pct = fit_font_size("100%", m.tile_w - 12, hl.PERCENT_FONT * text_percent / 100, weight="heavy")
    assert estimated_width("100%", pct, weight="heavy") <= m.tile_w - 12 + 1e-6 or pct == MIN_FIT_PX
    assert m.tile_h == pytest.approx(hl.TILE_H * element_percent / 100, abs=0.11)   # heights follow the element size


@pytest.mark.parametrize("page_width", [430, 480, 600])
def test_original_sizes_are_kept_on_a_phone_wide_enough(page_width):
    m = hl.status_card_metrics(hl.card_inner_width(page_width, hl.STATUS_CARD_PADDING))
    assert (m.shrink, m.tile_w, m.tile_h, m.clock_font, m.clock_pad_h) == (1.0, 84.0, 64.0, 32.0, 18.0)


def test_narrow_phone_shrinks_clock_and_tiles_together_instead_of_overflowing():
    wide = hl.status_card_metrics(hl.card_inner_width(430, hl.STATUS_CARD_PADDING))
    narrow = hl.status_card_metrics(hl.card_inner_width(320, hl.STATUS_CARD_PADDING))
    assert narrow.tile_w < wide.tile_w and narrow.clock_font < wide.clock_font
    assert narrow.tile_w >= 46 and narrow.clock_font >= MIN_FIT_PX * 2    # still legible


# ============================================================ the real controls

def _card_at(page_width, risk=0.0, **kw):
    card = ThreatCard()
    card.apply_layout(page_width, **kw)
    svc = _service()
    svc.apply_server_threat_state(_state(score=risk))
    card.update_snapshot(svc.snapshot())
    return card


@pytest.mark.parametrize("page_width", WIDTHS)
@pytest.mark.parametrize("risk", [0.0, 7.0, 100.0])
def test_risk_percentage_stays_inside_its_tile(page_width, risk):
    card = _card_at(page_width, risk)
    text = card._risk_percent_text
    assert text.value == f"{int(round(risk))}%"
    room = card._square.width - 12
    assert estimated_width(text.value, text.size, weight="heavy") <= room + 1e-6 or text.size == MIN_FIT_PX
    assert card._risk_percent_text._get_attr("nowrap") is True         # a percentage is never split over two lines


@pytest.mark.parametrize("page_width", WIDTHS)
def test_whole_status_row_fits_the_real_card(page_width):
    card = _card_at(page_width, 100.0, text_percent=120)
    inner = hl.card_inner_width(page_width, hl.STATUS_CARD_PADDING)
    clock_w = (estimated_width(card._time_text.value, card._time_text.size, weight="bold",
                               letter_spacing=hl.CLOCK_LETTER_SPACING)
               + 2 * card._time_box.padding.left + 2 * hl.CLOCK_BORDER)
    columns = card._indicator_column_threat.width + card._indicator_column_risk.width
    assert clock_w + hl.CLOCK_GAP + columns + hl.INDICATOR_GAP <= inner + 0.5


def test_status_words_wrap_inside_their_column_and_are_sized_to_its_longest_word():
    card = _card_at(360, 0.0)
    for text, column in ((card._threat_status_text, card._indicator_column_threat),
                         (card._status_text, card._indicator_column_risk)):
        word = longest_word(text.value)
        assert estimated_width(word, text.size, weight="bold") <= column.width - 2 + 1e-6 or text.size == MIN_FIT_PX
        assert text.max_lines == 2                                     # wraps (never widens the row)


def test_layout_is_idempotent_and_never_drifts():
    card = ThreatCard()
    card.apply_layout(360, 120, 110)
    first = (card.metrics, card._risk_percent_text.size, card._time_text.size)
    for _ in range(5):
        card.apply_layout(360, 120, 110)
    assert (card.metrics, card._risk_percent_text.size, card._time_text.size) == first
    card.apply_layout(430, 100, 100)
    assert card.metrics.tile_w == 84.0 and card._time_text.size == 32.0   # exact design values again


def test_status_text_change_does_not_leave_a_stale_size():
    from app.models.alert_models import ThreatSnapshot

    card = ThreatCard()
    card.apply_layout(320)
    card._status_text.value = "Потенційна загроза"
    card._refit()
    small = card._status_text.size
    card._status_text.value = "Чисто"
    card._refit()
    assert card._status_text.size >= small


# ============================================================ the two stat tiles and the statistics panel

@pytest.mark.parametrize("page_width", WIDTHS)
@pytest.mark.parametrize("value", ["0", "42", "1234567", "99999999999"])
def test_big_counters_stay_inside_their_tiles(page_width, value):
    panel = StatsPanel()
    panel.apply_layout(page_width, 120)
    panel._active_value.value = value
    panel._messages_value.value = value
    panel._refit()
    inner = (hl.page_inner_width(page_width) - hl.STAT_TILE_SPACING) / 2 - 2 * hl.STAT_TILE_PAD_H - 2
    for text in (panel._active_value, panel._messages_value):
        assert estimated_width(value, text.size, weight="bold") <= inner + 1e-6 or text.size == MIN_FIT_PX
        assert text.max_lines == 1 and text.overflow == ft.TextOverflow.ELLIPSIS     # last-resort guard kept


def test_counters_keep_their_original_size_when_they_fit_and_original_paddings_are_restored():
    panel = StatsPanel()
    panel.apply_layout(360)
    assert panel._active_value.size == 30
    tile = panel.content.controls[0]
    assert (tile.padding.left, tile.padding.top) == (18, 14)           # original tile padding
    assert panel.content.spacing == 12


@pytest.mark.parametrize("page_width", WIDTHS)
def test_statistics_panel_values_fit_and_original_padding_is_restored(page_width):
    panel = StatisticsPanel()
    panel.apply_layout(page_width, 120)
    panel._updated_value.value = "17:46:48"
    panel._threats_value.value = "1234567"
    panel._refit()
    inner = hl.card_inner_width(page_width, hl.STATISTICS_PAD_H)
    room = (inner - hl.STATISTICS_TILE_SPACING) / 2 - 2 * hl.STATISTICS_TILE_PAD
    for text in (panel._updated_value, panel._threats_value):
        assert estimated_width(text.value, text.size, weight="bold") <= room + 1e-6 or text.size == MIN_FIT_PX
    assert panel.padding.left == 18


def test_updating_a_snapshot_refits_a_longer_number():
    svc = _service()
    panel = StatsPanel()
    panel.apply_layout(320)
    snap = svc.snapshot()
    snap = dataclasses.replace(snap, server_messages_processed=123456789)
    panel.update_snapshot(snap)
    assert panel._messages_value.value == "123456789"
    assert panel._messages_value.size < 30


# ============================================================ the Home view wires it together

def test_overview_resize_refits_every_card():
    overview = OverviewView()
    overview.resize(320)
    narrow = overview.threat_card.metrics.tile_w
    overview.resize(480)
    assert overview.threat_card.metrics.tile_w > narrow == overview.threat_card.metrics.tile_w - (84 - narrow)


def test_text_size_preference_cannot_push_numbers_out_of_their_tiles():
    overview = OverviewView()
    overview.resize(360)
    overview.apply_ui_prefs(UiPrefs(text_size_percent=120))
    inner = hl.card_inner_width(360, hl.STATUS_CARD_PADDING)
    assert overview.threat_card.metrics.required_width <= inner + 0.5
    card = overview.threat_card
    assert estimated_width(card._risk_percent_text.value, card._risk_percent_text.size, weight="heavy") <= card._square.width - 12 + 1e-6
    overview.apply_ui_prefs(UiPrefs())                                 # back to 100%: no drift from the 120% pass
    assert overview.stats_panel._active_value.size == 30


def test_element_size_preference_changes_heights_not_widths():
    overview = OverviewView()
    overview.resize(430)
    overview.apply_ui_prefs(UiPrefs(element_size_percent=120))
    card = overview.threat_card
    assert card._square.height == pytest.approx(64 * 1.2, abs=0.11) and card._square.width == 84
    assert overview.stats_panel._tiles[0].padding.top == pytest.approx(14 * 1.2, abs=0.11)
    overview.apply_ui_prefs(UiPrefs())
    assert card._square.height == 64


# ============================================================ the new preference is stored safely

def test_element_size_pref_roundtrips_defaults_and_rejects_garbage():
    assert UiPrefs().element_size_percent == 100
    assert UiPrefs.from_dict(UiPrefs(element_size_percent=110).to_dict()).element_size_percent == 110
    assert UiPrefs.from_dict({"text_size_percent": 110}).element_size_percent == 100            # older blob without it
    for bad in ("big", None, True, 9999, -3, float("nan")):
        assert UiPrefs.from_dict({"element_size_percent": bad}).element_size_percent == ELEMENT_SIZE_RANGE[3]
    assert UiPrefs.from_dict({"element_size_percent": 93}).element_size_percent == 95           # snaps to the step
    moved = UiPrefs(element_size_percent=110).moved("map", -1)
    assert moved.element_size_percent == 110 and moved.home_section_order[1] == "map"            # reorder keeps it
