"""Shared fixtures for the SAJ Modbus Home Assistant tests."""

import pytest


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let HA load custom_components/saj_modbus in every test."""
    return
