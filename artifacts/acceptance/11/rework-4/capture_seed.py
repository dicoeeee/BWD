"""Reuse ticket 11's isolated seed and loopback HTTP capture for this review round."""

import sys
from pathlib import Path

out = Path(__file__).resolve().parent
sys.path.insert(0, str(out.parent))
import capture

if __name__ == "__main__":
    capture.OUT = out
    capture.main()
