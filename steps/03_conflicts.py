"""Run one Keepsake step on its own. See docs/guide.md for options."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from keepsake.common import run_main  # noqa: E402
from keepsake.s3_conflicts import main  # noqa: E402

run_main(main)
