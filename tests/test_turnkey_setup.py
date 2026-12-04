from __future__ import annotations

from pathlib import Path

import pytest

from scripts.setup_wizard import ensure_env_file, parse_env_lines, validate_bot_token
from src.bot.app import ensure_initial_seed
from src.config import Config
from src.db.repository import SchoolRepository
from src.services.excel_io import parse_excel_upload


def test_validate_bot_token() -> None:
    assert validate_bot_token("123456789:AAHbcdefghijklmnopqrstuvwxyz123456") is True
    assert validate_bot_token("your_telegram_bot_token_here") is False
    assert validate_bot_token("") is False
    assert validate_bot_token("not-a-token") is False


def test_ensure_env_file_creates_and_preserves(tmp_path: Path) -> None:
    env_path = tmp_path / ".env"
    example_path = tmp_path / ".env.example"
    example_path.write_text(
        "BOT_TOKEN=your_telegram_bot_token_here\nADMIN_IDS=\nDB_PATH=data/school_schedule.db\nAUTO_SEED_DEMO=true\n",
        encoding="utf-8",
    )

    # Non-interactive without valid token must return False
    assert ensure_env_file(env_path, example_path, non_interactive=True) is False
    assert not env_path.exists()

    # Non-interactive with valid token + admin IDs creates .env cleanly
    token = "987654321:AAH_valid_token_string_1234567890"
    assert ensure_env_file(env_path, example_path, non_interactive=True, bot_token=token, admin_ids="111,222") is True
    parsed = parse_env_lines(env_path.read_text(encoding="utf-8"))
    assert parsed["BOT_TOKEN"] == token
    assert parsed["ADMIN_IDS"] == "111,222"
    assert parsed["AUTO_SEED_DEMO"] == "true"

    # Subsequent call with already-valid .env preserves it
    assert ensure_env_file(env_path, example_path, non_interactive=True) is True


@pytest.mark.asyncio
async def test_ensure_initial_seed(tmp_path: Path) -> None:
    db_off = tmp_path / "sub" / "no_seed.db"
    repo_off = SchoolRepository(db_off)
    await repo_off.init_db()
    cfg_off = Config(bot_token="1:abc", db_path=db_off, auto_seed_demo=False)
    assert await ensure_initial_seed(repo_off, cfg_off) is False
    assert await repo_off.get_classes() == []

    db_on = tmp_path / "sub" / "with_seed.db"
    repo_on = SchoolRepository(db_on)
    await repo_on.init_db()
    cfg_on = Config(bot_token="1:abc", db_path=db_on, auto_seed_demo=True)
    assert await ensure_initial_seed(repo_on, cfg_on) is True
    assert len(await repo_on.get_classes()) == 45
    # Second call should be a no-op
    assert await ensure_initial_seed(repo_on, cfg_on) is False


def test_exported_templates_exist_and_parse() -> None:
    root = Path(__file__).resolve().parent.parent
    empty_tpl = root / "data" / "shablon_empty.xlsx"
    seed_tpl = root / "data" / "shablon_school_45_classes.xlsx"
    assert empty_tpl.exists()
    assert seed_tpl.exists()

    res_empty = parse_excel_upload(empty_tpl.read_bytes())
    assert not res_empty.errors
    assert len(res_empty.classes) == 2

    res_seed = parse_excel_upload(seed_tpl.read_bytes())
    assert not res_seed.errors
    assert len(res_seed.classes) == 45
