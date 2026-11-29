"""Import the integration's Home-Assistant-free modules without HA installed.

`custom_components/marspro/__init__.py` imports Home Assistant, so a plain
import of the package fails outside an HA install. A bare package object is
registered instead, pointing at the same directory: its submodules (and their
relative imports such as `from .const import ...`) load normally, and the
package `__init__` never runs.
"""
import importlib
import pathlib
import sys
import types

_PKG = "marspro_pure"
_DIR = pathlib.Path(__file__).resolve().parent.parent / "custom_components" / "marspro"

if _PKG not in sys.modules:
    package = types.ModuleType(_PKG)
    package.__path__ = [str(_DIR)]
    sys.modules[_PKG] = package


def load(name: str):
    return importlib.import_module(f"{_PKG}.{name}")
