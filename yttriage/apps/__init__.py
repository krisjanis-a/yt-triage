"""Mini-apps: small tools built on the core library. Each app module defines APP = App(...).
An app reads the local DB (and may call the LLM); it never touches YouTube directly or sees credentials.

To add one: create apps/<name>.py with `APP = App(name, title, description, fields, run, icon=...)` and add it to
MODULES. run(conn, cfg, params) -> (title, markdown); the result is saved to Outputs. `icon` is an inline SVG
(viewBox 0 0 48 48) shown on the app's tile; leave it empty for a generic one."""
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
    icon: str = ""
    href: str = ""                # interactive app with its own page: the tile links here and `run` is unused


GENERIC_ICON = ('<svg viewBox="0 0 48 48"><rect x="8" y="8" width="14" height="14" rx="4" fill="#60a5fa"/>'
                '<rect x="26" y="8" width="14" height="14" rx="4" fill="#f472b6"/><rect x="8" y="26" width="14" '
                'height="14" rx="4" fill="#34d399"/><rect x="26" y="26" width="14" height="14" rx="4" fill="#fbbf24"/></svg>')

MODULES = ["wl_curator", "watch_later_cleanup", "digest", "learning_plan"]


def registry() -> dict[str, App]:
    return {m: importlib.import_module(f"{__name__}.{m}").APP for m in MODULES}
