"""For tests: import a command that has no .py extension."""
import importlib.util
import sys
from importlib.machinery import SourceFileLoader


def load_script(name, path):
    loader = SourceFileLoader(name, str(path))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(name, loader))
    sys.modules[name] = module  # dataclasses look their module up here
    loader.exec_module(module)
    return module
