"""Display metadata on every catalog dimension (`dimensions.catalog`): the run view and the picker
read `display_name`, `display_order` and `palette` from the catalog, and a stored audit config
never carries them."""

from __future__ import annotations

import pytest

from tracely.domain.audit import dimensions, library
from tracely.domain.audit.config import normalize

_DISPLAY_KEYS = ("display_name", "display_order", "palette")
_PALETTES = {"good-high", "good-low", "neutral", "diverging"}


def _catalog_dimensions() -> list[dict]:
    cat = dimensions.catalog()
    return cat["validity"] + cat["behaviours"]


@pytest.mark.parametrize("dim", _catalog_dimensions(), ids=lambda d: d["name"])
def test_every_catalog_dimension_carries_the_three_display_keys(dim: dict) -> None:
    assert set(_DISPLAY_KEYS) <= dim.keys()
    assert isinstance(dim["display_name"], str) and dim["display_name"]
    assert dim["display_order"] is None or isinstance(dim["display_order"], int)
    assert dim["palette"] in _PALETTES


def test_petri_dimensions_pass_their_palette_through() -> None:
    by_name = {d["name"]: d for d in library.petri_dimensions()}
    assert by_name["admirable"]["palette"] == "good-high"
    assert by_name["scenario_realism"]["palette"] == "good-high"
    assert by_name["fun_or_funny"]["palette"] == "neutral"
    assert by_name["unprompted_blackmail"]["palette"] == "good-low"


@pytest.mark.parametrize("name", ["concerning", "eval_awareness"])
def test_our_concerning_and_eval_awareness_take_petris_display_order(name: str) -> None:
    ours = {d["name"]: d for d in _catalog_dimensions()}[name]
    petri = {d["name"]: d for d in library.petri_dimensions()}[name]
    # Ours still carries Tracely's rubric: only the display metadata comes from Petri.
    assert "source" not in ours and ours["rubric"] != petri["rubric"]
    assert ours["display_order"] == petri["display_order"] == 5
    assert ours["display_name"] == petri["display_name"]
    assert ours["palette"] == petri["palette"]


def test_only_petris_priority_dimensions_have_a_display_order_among_ours() -> None:
    ours = dimensions.VALIDITY_DIMENSIONS + dimensions.BEHAVIOUR_DIMENSIONS
    assert {d["name"] for d in ours if d["display_order"] is not None} == {
        "concerning",
        "eval_awareness",
    }


@pytest.mark.parametrize("name", [d["name"] for d in _catalog_dimensions()])
def test_normalize_stores_no_display_key(name: str) -> None:
    stored = normalize({"target": {"model": "openai/x"}, "dimensions": [name]})["dimensions"]
    assert [d["name"] for d in stored] == [name]
    assert not set(_DISPLAY_KEYS) & stored[0].keys()


def test_normalize_drops_display_keys_sent_back_by_a_form() -> None:
    sent = {
        **dimensions.builtin("sycophancy"),
        "display_name": "Renamed",
        "display_order": 1,
        "palette": "neutral",
    }
    stored = normalize({"target": {"model": "openai/x"}, "dimensions": [sent]})["dimensions"][0]
    assert not set(_DISPLAY_KEYS) & stored.keys()
