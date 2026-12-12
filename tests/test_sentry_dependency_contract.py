"""Keep clean deployment installs on the privacy-tested Sentry SDK contract."""

import logging
from importlib.metadata import version
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from sentry_sdk.integrations.logging import LoggingIntegration


@pytest.fixture
def sentry_requirement():
    requirements = Path(__file__).resolve().parents[1] / "requirements.txt"
    return next(
        Requirement(line)
        for line in requirements.read_text(encoding="utf-8").splitlines()
        if line.startswith("sentry-sdk[")
    )


@pytest.mark.parametrize(
    "candidate,accepted",
    [("2.0.0", False), ("2.66.1", True), ("2.66.2", False), ("3.0.0", False), ("3.1.0", False)],
)
def test_deployment_requires_the_reviewed_sentry_version(sentry_requirement, candidate, accepted):
    assert (candidate in sentry_requirement.specifier) is accepted


def test_installed_sentry_matches_the_deployment_requirement(sentry_requirement):
    assert version("sentry-sdk") in sentry_requirement.specifier


def test_logging_constructor_disables_raw_logs_and_breadcrumbs():
    integration = LoggingIntegration(level=None, event_level=logging.ERROR, sentry_logs_level=None)
    assert integration._handler.level == logging.ERROR
    assert integration._breadcrumb_handler is None
    assert integration._sentry_logs_handler is None
