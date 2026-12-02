"""Regression tests for issue #225: entities while `maxFlowTemperature` is null."""

from __future__ import annotations

from types import SimpleNamespace

from pydantic import ValidationError

from custom_components.tado_hijack.definitions import (
    _flow_temp_supported,
    _get_flow_auto_adaptation,
    _get_flow_temp_max,
    _get_flow_temp_min,
    _get_max_flow_temperature,
)
from custom_components.tado_hijack.lib.tadox_models import (
    TadoXFlowTempSettings,
    fold_written_flow_temp,
)

_NULL_MAX_PAYLOAD = {
    "maxFlowTemperature": None,
    "maxFlowTemperatureConstraints": {"min": 25, "max": 80},
    "autoAdaptation": {"enabled": False, "maxFlowTemperature": None},
}


def _coord(ft: object | None) -> SimpleNamespace:
    return SimpleNamespace(data=SimpleNamespace(flow_temp=ft))


def test_null_max_flow_temperature_validates() -> None:
    """`None` must not blow up validation — the state is legitimate (#225)."""
    settings = TadoXFlowTempSettings.model_validate(_NULL_MAX_PAYLOAD)
    assert settings.max_flow_temperature is None


def test_entities_supported_with_null_max_flow_temperature() -> None:
    """Entities must exist while no maximum has ever been set."""
    settings = TadoXFlowTempSettings.model_validate(_NULL_MAX_PAYLOAD)
    c = _coord(settings)
    assert _flow_temp_supported(c)
    assert _get_max_flow_temperature(c) is None
    assert _get_flow_temp_min(c) == 25.0
    assert _get_flow_temp_max(c) == 80.0
    assert _get_flow_auto_adaptation(c) is False


def test_set_max_flow_temperature_still_required_after_write() -> None:
    """Setting a value through the null-state number reaches the API anyway."""
    settings = TadoXFlowTempSettings.model_validate(_NULL_MAX_PAYLOAD)
    folded = fold_written_flow_temp(
        settings,
        {"maxFlowTemperature": 55},
    )
    assert folded is not None
    assert folded.max_flow_temperature == 55.0
    assert folded is not settings


def test_min_max_fall_back_without_constraints() -> None:
    """Schema drift: absent constraints fall back to the advertised defaults."""
    settings = TadoXFlowTempSettings.model_validate(
        {"maxFlowTemperature": None, "autoAdaptation": {"enabled": False}}
    )
    c = _coord(settings)
    assert _get_flow_temp_min(c) == 20.0
    assert _get_flow_temp_max(c) == 75.0


def test_missing_max_flow_temperature_key_defaults_to_none() -> None:
    """A completely absent field must not fail validation either."""
    settings = TadoXFlowTempSettings.model_validate({})
    assert settings.max_flow_temperature is None


def test_non_numeric_max_flow_temperature_still_fails() -> None:
    """Only `null` is tolerated; garbage keeps failing loudly."""
    try:
        TadoXFlowTempSettings.model_validate(
            {**_NULL_MAX_PAYLOAD, "maxFlowTemperature": "hot"}
        )
    except ValidationError:
        pass
    else:  # pragma: no cover
        raise AssertionError("non-numeric value must fail validation")
