import importlib
import sys
from pathlib import Path
from types import ModuleType

import main


def test_plugin_can_be_imported_as_package():
    plugin_dir = Path(main.__file__).resolve().parent
    package_name = "_astrbot_plugin_gameinfo_package_test"
    package = ModuleType(package_name)
    package.__path__ = [str(plugin_dir)]
    sys.modules[package_name] = package
    try:
        module = importlib.import_module(f"{package_name}.main")
    finally:
        sys.modules.pop(f"{package_name}.main", None)
        sys.modules.pop(f"{package_name}.gameinfo_utils", None)
        sys.modules.pop(package_name, None)

    assert module.FzInfoPlugin is not None
    assert module.validate_public_http_url is not None
