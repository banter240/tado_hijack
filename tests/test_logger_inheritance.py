"""Sub-module loggers must follow the domain root level (#235).

get_redacted_logger used to pin INFO on every child at import time, so
logger.set_level: custom_components.tado_hijack: debug changed nothing
below the domain root — debug lines from helpers stayed invisible.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest

import custom_components.tado_hijack.helpers.logging_utils as lu


@pytest.fixture(autouse=True)
def _restore_levels() -> Iterator[None]:
    """Snapshot and restore manager state around each test."""
    before = dict(logging.root.manager.loggerDict)
    domain = logging.getLogger(lu._DOMAIN_ROOT_LOGGER)
    domain_before = domain.level
    yield
    logging.getLogger(lu._DOMAIN_ROOT_LOGGER).setLevel(domain_before)
    for name in list(logging.root.manager.loggerDict):
        if name not in before:
            del logging.root.manager.loggerDict[name]


def _child_name() -> str:
    return f"{lu._DOMAIN_ROOT_LOGGER}.helpers.some_test_module"


def test_child_does_not_pin_a_level() -> None:
    """A child logger must stay NOTSET so it inherits from the domain root."""
    child = lu.get_redacted_logger(_child_name())
    assert child.level == logging.NOTSET


def test_domain_root_pins_the_current_level() -> None:
    """The domain root itself keeps the tracked level."""
    lu.set_redacted_log_level("debug")
    root = lu.get_redacted_logger(lu._DOMAIN_ROOT_LOGGER)
    assert root.level == logging.DEBUG


def test_set_level_reaches_existing_children() -> None:
    """logger.set_level semantics: enabling debug lights up children too."""
    child = lu.get_redacted_logger(_child_name())
    assert child.isEnabledFor(logging.DEBUG) is False

    lu.set_redacted_log_level("debug")

    assert child.level == logging.NOTSET
    assert child.isEnabledFor(logging.DEBUG) is True


def test_set_level_releases_levels_pinned_by_old_versions() -> None:
    """A level pinned by the previous code is released to NOTSET."""
    child = lu.get_redacted_logger(_child_name())
    child.setLevel(logging.INFO)

    lu.set_redacted_log_level("debug")

    assert child.level == logging.NOTSET
    assert child.isEnabledFor(logging.DEBUG) is True


def test_tadoasync_root_follows_too() -> None:
    """The tadoasync root is a managed root, not a released child."""
    child = lu.get_redacted_logger("tadoasync.models")
    child.setLevel(logging.INFO)

    lu.set_redacted_log_level("warning")

    assert logging.getLogger("tadoasync").level == logging.WARNING
    # The child was released, inheritance restores the warning level.
    assert child.level == logging.NOTSET
    assert child.getEffectiveLevel() == logging.WARNING


def test_filters_survive_repeat_creation() -> None:
    """Repeated calls must not stack filters (pre-existing behaviour)."""
    name = _child_name()
    first = lu.get_redacted_logger(name)
    second = lu.get_redacted_logger(name)
    types = {type(f) for f in first.filters}
    assert types == {lu.TadoVersionFilter, lu.TadoRedactionFilter}
    assert second is first
