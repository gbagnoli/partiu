"""Exercise the migration paths required when this repository is a fork."""

from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect, text

from alembic import command

LAST_DEPLOYED_REVISION = "0059_trip_image_credit"


def _config(db_path: Path) -> Config:
    project_root = Path(__file__).resolve().parents[2]
    config = Config(str(project_root / "alembic.ini"))
    config.set_main_option("script_location", str(project_root / "alembic"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{db_path}")
    return config


def _head(config: Config) -> str:
    heads = ScriptDirectory.from_config(config).get_heads()
    assert len(heads) == 1, f"Expected one Alembic head, found: {heads}"
    return heads[0]


class TestForkMigrations:
    @pytest.mark.parametrize(
        "starting_revision",
        [None, "0058_deploy_usage", LAST_DEPLOYED_REVISION],
        ids=["fresh", "previous-schema", "last-deployed"],
    )
    def test_single_head_and_upgrade_paths(
        self, tmp_path: Path, starting_revision: str | None
    ) -> None:
        config = _config(tmp_path / f"{starting_revision or 'fresh'}.sqlite")
        expected_head = _head(config)

        if starting_revision is not None:
            command.upgrade(config, starting_revision)

        db_url = config.get_main_option("sqlalchemy.url")
        assert db_url is not None
        engine = create_engine(db_url)
        try:
            with engine.connect() as connection:
                if starting_revision is not None:
                    before = connection.execute(
                        text("SELECT version_num FROM alembic_version")
                    ).scalar_one()
                    assert before == starting_revision

            command.upgrade(config, "head")

            with engine.connect() as connection:
                after = connection.execute(
                    text("SELECT version_num FROM alembic_version")
                ).scalar_one()
            assert after == expected_head
            assert "image_credit" in {
                column["name"] for column in inspect(engine).get_columns("trips")
            }
        finally:
            engine.dispose()
