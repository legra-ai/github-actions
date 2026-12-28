"""Tests that are named by path instead of discovered are isolated too."""
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
import isolation
