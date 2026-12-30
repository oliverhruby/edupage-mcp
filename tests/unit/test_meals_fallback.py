"""Offline tests for the get_meals fallback merging in `_meals_payload`.

The two fallback sources (public canteen widget, novyListok page) can each
publish only some meal slots, and the canteen parser returns an all-None dict
(not None) when the widget is present but has no menu for the date. Neither
shape may hide slots the other source publishes.

Run with:  python -m pytest tests/unit -q
"""

from datetime import date
from types import SimpleNamespace

import edupage_mcp as m

DAY = date(2026, 9, 10)
EMPTY = {slot: None for slot in m._ALL_MEAL_SLOTS}


def _slots(**filled):
    return {**EMPTY, **filled}


class _NoPersonalMeals:
    def get_meals(self, d):
        return None


class _PersonalLunchOnly:
    def get_meals(self, d):
        return SimpleNamespace(
            snack=None, lunch={"title": "Lunch"}, afternoon_snack=None,
            breakfast=None, dinner=None,
        )


def test_empty_canteen_widget_does_not_block_novylistok(monkeypatch):
    # The real parser returns all-None (not None) for a widget with no menu
    # for the requested date; that answer must not end the fallback chain.
    empty = m._parse_canteen_menu('<div id="menu_CanteenMenu_1"></div>', DAY)
    assert empty == EMPTY
    monkeypatch.setattr(m, "_fetch_canteen_menu", lambda client, d: empty)
    monkeypatch.setattr(
        m, "_fetch_novylistok",
        lambda client, d: _slots(lunch={"title": "Lunch"}),
    )
    result = m._meals_payload(_NoPersonalMeals(), DAY, "school")
    assert result["lunch"] == {"title": "Lunch"}


def test_fallbacks_merge_slot_by_slot_earlier_source_wins(monkeypatch):
    monkeypatch.setattr(
        m, "_fetch_canteen_menu",
        lambda client, d: _slots(lunch={"title": "Canteen lunch"}),
    )
    monkeypatch.setattr(
        m, "_fetch_novylistok",
        lambda client, d: _slots(
            lunch={"title": "NovyListok lunch"}, dinner={"title": "Dinner"}),
    )
    result = m._meals_payload(_NoPersonalMeals(), DAY, "school")
    assert result["lunch"] == {"title": "Canteen lunch"}
    assert result["dinner"] == {"title": "Dinner"}
    assert result["breakfast"] is None


def test_breakfast_dinner_supplement_uses_both_fallbacks(monkeypatch):
    monkeypatch.setattr(
        m, "_fetch_canteen_menu",
        lambda client, d: _slots(breakfast={"title": "Breakfast"}),
    )
    monkeypatch.setattr(
        m, "_fetch_novylistok",
        lambda client, d: _slots(dinner={"title": "Dinner"}),
    )
    result = m._meals_payload(_PersonalLunchOnly(), DAY, "school")
    assert result["breakfast"] == {"title": "Breakfast"}
    assert result["lunch"] == {"title": "Lunch"}
    assert result["dinner"] == {"title": "Dinner"}


def test_no_meals_anywhere_still_returns_all_none(monkeypatch):
    monkeypatch.setattr(m, "_fetch_canteen_menu", lambda client, d: dict(EMPTY))
    monkeypatch.setattr(m, "_fetch_novylistok", lambda client, d: None)
    assert m._meals_payload(_NoPersonalMeals(), DAY, "school") == EMPTY
