from functools import cache
from pathlib import Path

_INSTRUCTIONS_DIR = Path(__file__).resolve().parent


@cache
def load_instruction(name):
    return (_INSTRUCTIONS_DIR / name).read_text(encoding="utf-8").strip()
