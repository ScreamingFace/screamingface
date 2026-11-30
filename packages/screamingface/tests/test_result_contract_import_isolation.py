from __future__ import annotations

import subprocess
import sys


def test_engine_event_contract_import_does_not_require_the_streaming_parser() -> None:
    probe = "import sys\nsys.modules['ijson'] = None\nimport screamingface._engine.contract\n"

    subprocess.run([sys.executable, "-I", "-c", probe], check=True)
