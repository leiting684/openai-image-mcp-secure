import json
import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"


def test_workflows_parse_and_only_ci_can_run():
    paths = sorted((*WORKFLOWS.glob("*.yaml"), *WORKFLOWS.glob("*.yml")))
    assert [p.name for p in paths] == ["ci.yml"]
    ci = yaml.load(paths[0].read_text("utf-8"), Loader=yaml.BaseLoader)
    assert ci["on"] == {"pull_request": {"branches": ["main"]}, "push": {"branches": ["**"]},
                        "workflow_dispatch": ""}
    assert ci["permissions"] == {"contents": "read"} and set(ci["jobs"]) == {"test"}
    job = ci["jobs"]["test"]
    assert job["runs-on"] == "windows-latest" and job["strategy"]["matrix"]["python"] == ["3.12", "3.13"]
    assert "permissions" not in job and "if" not in job


def test_ci_is_repository_independent_and_has_no_publish_step():
    ci = yaml.load((WORKFLOWS / "ci.yml").read_text("utf-8"), Loader=yaml.BaseLoader)
    steps = ci["jobs"]["test"]["steps"]
    actions = [s["uses"] for s in steps if "uses" in s]
    assert [a.split("@")[0] for a in actions] == ["actions/checkout", "astral-sh/setup-uv"]
    assert all(re.fullmatch(r".+@[0-9a-f]{40}", a) for a in actions)
    assert steps[0]["with"]["persist-credentials"] == "false"
    commands = [s["run"] for s in steps if "run" in s]
    assert commands == ['uv sync --locked --python "${{ matrix.python }}"',
                        "./.venv/Scripts/python.exe -m pytest -q",
                        "./.venv/Scripts/python.exe tests/windows_vault_smoke.py"]
    serialized = json.dumps(ci).lower()
    assert all(word not in serialized for word in ("github.repository", "rogadev", "gh release", "contents: write"))
    assert (ROOT / ".python-version").read_text().strip() == "3.12"


def test_client_templates_use_client_specific_stdio_fields():
    for name in ("antigravity", "amazon-quick"):
        doc = json.loads((ROOT / "examples" / f"{name}.json").read_text("utf-8"))
        entry = doc["mcpServers"]["openai-images"]
        expected = {"command", "args", "timeoutSeconds" if name == "antigravity" else "transport"}
        assert set(entry) == expected and entry["args"] == ["--client", name]
        assert entry["command"].endswith("openai-image-mcp.exe")
        if name == "antigravity":
            assert entry["timeoutSeconds"] == 360
        else:
            assert entry["transport"] == "stdio"
