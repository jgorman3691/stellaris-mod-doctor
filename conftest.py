"""Pytest configuration to disable problematic system plugins."""
import sys

# Disable problematic system plugins
pytest_plugins = []

def pytest_configure(config):
    """Disable plugin discovery to avoid system package conflicts."""
    pass
