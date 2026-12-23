"""Starts a module of this repository, or pytest, with the repository last on the import path.

usage: python -P factory/launch.py MODULE [ARGUMENT ...]

The root of a pull request may hold any file. Behind the standard library and the installed packages,
a planted yaml.py or json/ there is never imported.
"""
import runpy
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.append(str(Path(__file__).resolve().parent.parent))
    del sys.argv[0]
    runpy.run_module(sys.argv[0], run_name="__main__", alter_sys=True)
