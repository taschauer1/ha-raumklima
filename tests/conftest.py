"""The rule modules (rules, learning, notify_rules, suggest) have no Home Assistant imports. The package __init__ does -
so the tests register an empty package "raumklima" pointing at the folder, and the real __init__ is never executed.
That way the tests run with plain pytest, without Home Assistant installed."""

import sys
import types
from pathlib import Path

_package = types.ModuleType("raumklima")
_package.__path__ = [str(Path(__file__).resolve().parent.parent / "custom_components" / "raumklima")]
sys.modules["raumklima"] = _package
