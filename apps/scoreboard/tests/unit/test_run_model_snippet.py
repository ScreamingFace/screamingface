"""The copied model recipe stays data in executable Python, never a benchmark run."""

import ast
import json
import subprocess
import sys
from pathlib import Path
from types import ModuleType, SimpleNamespace

import pytest

PORTAL = Path(__file__).resolve().parents[2] / "portal"


@pytest.mark.parametrize(
    "recipe",
    [
        "(model:0.0:/openrouter/example($input)!'Answer.')!'$model'",
        "(candidate:0.0:'model recipe', cases:0.0:/benchmarks/demo/v1)!'$cases'",
        'quotes"\\\n\t; unexpected_call(); #',
        "emoji 😱 and separators \u2028\u2029 and null \x00",
    ],
)
def test_model_snippet_calls_chat_with_the_exact_recipe(
    recipe: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    generated = subprocess.run(
        [
            "node",
            "-e",
            "const fs=require('node:fs');"
            "const L=require('./leaderboard-logic.js');"
            "process.stdout.write(L.runModelSnippet(JSON.parse(fs.readFileSync(0,'utf8'))));",
        ],
        cwd=PORTAL,
        input=json.dumps(recipe),
        text=True,
        capture_output=True,
        check=True,
    ).stdout
    tree = ast.parse(generated)
    calls: list[dict[str, object]] = []
    printed: list[str] = []

    def create(**kwargs: object) -> SimpleNamespace:
        calls.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="reply"))])

    sdk = ModuleType("screamingface")
    setattr(sdk, "Url4", str)
    setattr(sdk, "chat", SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setitem(sys.modules, "screamingface", sdk)
    # No evaluate, submission or network API is provided: only the public chat interface.
    exec(compile(tree, "copied-run-model.py", "exec"), {"print": printed.append})
    assert calls == [{"model": recipe, "messages": [{"role": "user", "content": "What is 2 + 2?"}]}]
    assert printed == ["reply"]
