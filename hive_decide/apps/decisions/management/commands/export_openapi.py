"""Export the API schema to `openapi.json`, the contract shared with the frontend."""

import json
from pathlib import Path
from typing import Any

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError, CommandParser

from hive_decide.api import api


def render_schema() -> str:
    """The schema as text whose bytes only change when the API does: sorted keys, indented."""
    return json.dumps(api.get_openapi_schema(), indent=2, sort_keys=True) + "\n"


class Command(BaseCommand):
    help = "Write the OpenAPI schema to openapi.json in the repo root."

    def add_arguments(self, parser: CommandParser) -> None:
        parser.add_argument(
            "--output",
            type=Path,
            default=Path(settings.BASE_DIR) / "openapi.json",
            help="Schema file to write or check (default: openapi.json in the repo root).",
        )
        parser.add_argument(
            "--check",
            action="store_true",
            help="Write nothing; fail if the file differs from the current schema.",
        )

    def handle(self, *args: Any, **options: Any) -> None:
        output: Path = options["output"]
        schema = render_schema()
        if options["check"]:
            committed = output.read_text(encoding="utf-8") if output.exists() else None
            if committed != schema:
                raise CommandError(
                    f"{output} is out of date with the API. "
                    "Run `manage.py export_openapi` and commit the result."
                )
            self.stdout.write(f"{output} matches the API schema.")
            return
        output.write_text(schema, encoding="utf-8")
        self.stdout.write(f"Wrote {output}")
