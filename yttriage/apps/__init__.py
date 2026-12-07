"""Mini-apps: small tools built on the core library. Each app module defines APP = App(...).
An app reads the local DB (and may call the LLM); it never touches YouTube directly or sees credentials.

To add one: create apps/<name>.py with `APP = App(name, title, description, fields, run)` and add it to MODULES.
run(conn, cfg, params) -> (title, markdown); the result is saved to Outputs."""
import importlib
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class Field:
    name: str
    label: str
    kind: str = "text"            # text | textarea | playlist | select | checkbox
    options: list[str] = field(default_factory=list)
    default: str = ""
    help: str = ""


@dataclass
class App:
    name: str
    title: str
    description: str
    fields: list[Field]
    run: Callable
    uses_llm: bool = True


MODULES = ["learning_plan", "playlist_cleanup", "digest"]


def registry() -> dict[str, App]:
    return {m: importlib.import_module(f"{__name__}.{m}").APP for m in MODULES}
