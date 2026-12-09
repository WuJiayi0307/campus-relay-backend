"""生成前端可导入的 OpenAPI 规范，不创建演示账号。"""
from pathlib import Path
import json
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from app.config import Settings
from app.main import create_app


if __name__ == "__main__":
    destination = ROOT / "docs" / "openapi.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(json.dumps(create_app(Settings(demo_mode=False)).openapi(),
                                     ensure_ascii=False, indent=2), encoding="utf-8")
    print(destination)
