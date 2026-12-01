"""Shared configuration of the test suite.

Qt must be told to use the windowless platform plugin before any Qt module is
imported, so the environment variable is set at collection time.
"""

import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
