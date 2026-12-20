"""Load the school sources and short descriptions used by the map and answers."""

from functools import lru_cache
import json
from pathlib import Path


# 건물에 연결할 소개 문구 구성
@lru_cache(maxsize=1)
def building_introductions():
    path = Path(__file__).with_suffix(".json")
    data = json.loads(path.read_text(encoding="utf-8"))
    return {
        name: {"text": text, "sources": [
            {"title": data["sources"][key][0], "url": data["sources"][key][1]} for key in keys
        ]}
        for name, (text, *keys) in data["places"].items()
    }
