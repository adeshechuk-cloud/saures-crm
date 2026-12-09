"""Chromium choice shared by local browser tests and clean CI runners."""
from __future__ import annotations
import os
import shutil
from pathlib import Path


def chromium_options():
    explicit = os.environ.get('CHROMIUM_BIN')
    if explicit:
        path = shutil.which(explicit) or (explicit if Path(explicit).is_file() else None)
        if not path:
            raise RuntimeError('CHROMIUM_BIN does not resolve to an executable')
    else:
        path = shutil.which('chromium') or shutil.which('chromium-browser')
    # If there is no system Chromium, use the browser downloaded by Playwright.
    return ({'executable_path': str(path)} if path else {})
