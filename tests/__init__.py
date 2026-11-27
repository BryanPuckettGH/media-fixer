"""Test package setup.

Tests must not depend on the user's own saved choices in config.local.json, so
point Plex Fixer at an empty config folder for the whole test run (subprocesses
inherit it through the environment).
"""
import atexit
import os
import shutil
import tempfile

_EMPTY_CONFIG_DIR = tempfile.mkdtemp(prefix="plexfixer-test-config-")
os.environ["PLEXFIXER_CONFIG_DIR"] = _EMPTY_CONFIG_DIR
atexit.register(shutil.rmtree, _EMPTY_CONFIG_DIR, True)

# Tests must not use the user's own fixes.json either (plexfixer.fixes.ENV_FIXES).
os.environ["PLEXFIXER_FIXES"] = "none"
