"""Print the dashboard API schema: ``python -m nestyx_gate.control.openapi``.

The running gateway does not publish it. The frontend generates its types from
the committed copy in ``frontend/openapi.json``.
"""

from __future__ import annotations

import json

from ..common.config import Config
from .app import create_app


def main() -> None:
    schema = create_app(Config(), with_ipc=False).openapi()
    print(json.dumps(schema, indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
