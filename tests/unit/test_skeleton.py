"""Smoke checks for the Phase 0 package skeleton."""

import importlib

import planner

SUBPACKAGES = (
    "planner.schemas",
    "planner.services",
    "planner.tools",
    "planner.data",
    "planner.data.providers",
    "planner.graph",
    "planner.observability",
)


def test_planner_package_imports() -> None:
    assert planner.__version__ == "0.1.0"


def test_subpackages_import() -> None:
    for name in SUBPACKAGES:
        module = importlib.import_module(name)
        assert module.__doc__
