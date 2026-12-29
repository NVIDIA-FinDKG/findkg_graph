import sys
from pathlib import Path

GRAPH_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(GRAPH_DIR))
