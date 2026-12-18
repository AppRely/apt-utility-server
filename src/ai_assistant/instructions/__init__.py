from functools import lru_cache
from pathlib import Path


_INSTRUCTIONS_DIR = Path(__file__).resolve().parent


@lru_cache(maxsize=None)
def load_instruction(name):
    return (_INSTRUCTIONS_DIR / name).read_text(encoding="utf-8").strip()
