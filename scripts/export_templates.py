from __future__ import annotations

import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from src.services.excel_io import generate_template_workbook  # noqa: E402


def main() -> None:
    data_dir = ROOT_DIR / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    empty_path = data_dir / "shablon_empty.xlsx"
    empty_path.write_bytes(generate_template_workbook(prefilled=False))

    seed_path = data_dir / "shablon_school_45_classes.xlsx"
    seed_path.write_bytes(generate_template_workbook(prefilled=True))

    print(f"Созданы шаблоны:\n  - {empty_path}\n  - {seed_path}")


if __name__ == "__main__":
    main()
