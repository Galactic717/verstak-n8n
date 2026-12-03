import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import build_workflows as bw  # noqa: E402

PLACEHOLDERS = {key: f"<{key}-id>" for key in bw.NAMES}


def without_ids(wf):
