"""import_agents tests — crewai agents.yaml → gameplan profiles."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from gameplan.import_agents import import_agents, role_profiles, specialist_profiles
import yaml

FIXTURE = {
    "projects": {
        "project": {
            "repo": "example/project",
            "deep_path": {
                "specialists": [
                    {
                        "name": "codebase-scout",
                        "profile": "example-fast-coder",
                        "model": "MiniMax-M2.7-highspeed",
                        "provider": "minimax-oauth",
                        "base_url": "https://api.minimax.io/anthropic",
                        "prompt_focus": "Explore the repo. Cite file paths.",
                    },
                    {
                        "name": "edge-case-finder",
                        "profile": "example-fast-coder",
                        "model": "MiniMax-M2.7-highspeed",
                        "provider": "minimax-oauth",
                        "base_url": "https://api.minimax.io/anthropic",
                        "prompt_focus": "List every edge case.",
                    },
                ]
            },
            "agents": {
                "coder": [
                    {"profile": "example-coder", "model": "MiniMax-M3",
                     "provider": "minimax-oauth", "base_url": "https://api.minimax.io/anthropic"},
                    {"profile": "example-coder-k25", "model": "kimi-k2.5",
                     "provider": "kimi-coding", "base_url": "https://api.kimi.com/coding"},
                ],
                "validator": {"profile": "example-validator", "model": "k3",
                              "provider": "kimi-coding", "base_url": "https://api.kimi.com/coding"},
            },
        }
    }
}


@pytest.fixture()
def agents_yaml(tmp_path: Path) -> Path:
    p = tmp_path / "agents.yaml"
    p.write_text(yaml.safe_dump(FIXTURE))
    return p


class TestSpecialists:
    def test_specialist_profiles_carry_focus_and_constraints(self, agents_yaml: Path) -> None:
        profiles = import_agents(agents_yaml, "project")
        assert [p.name for p in profiles] == ["project-codebase-scout", "project-edge-case-finder"]
        scout = profiles[0]
        assert "Explore the repo" in scout.system_prompt
        assert "Do NOT modify any files" in scout.system_prompt
        assert "{{state.issue_number}}" in scout.prompt_template
        assert scout.validate() == []

    def test_provider_ids_are_mapped(self, agents_yaml: Path) -> None:
        profiles = import_agents(agents_yaml, "project")
        assert profiles[0].model_provider == "minimax"  # not minimax-oauth
        assert profiles[0].model_id == "MiniMax-M2.7-highspeed"
        assert profiles[0].model_base_url == "https://api.minimax.io/anthropic"


class TestRoles:
    def test_roles_are_opt_in(self, agents_yaml: Path) -> None:
        assert role_profiles(yaml.safe_load(agents_yaml.read_text()), "project") != []
        without = import_agents(agents_yaml, "project")
        assert all("coder-m3" not in p.name for p in without)

    def test_chain_entries_get_position_suffixes(self, agents_yaml: Path) -> None:
        profiles = import_agents(agents_yaml, "project", include_roles=True)
        names = [p.name for p in profiles]
        assert "example-coder" in names
        assert "example-coder-k25-2" in names  # second chain entry
        assert "example-validator" in names
        k25 = next(p for p in profiles if p.name == "example-coder-k25-2")
        assert k25.model_provider == "kimi-for-coding"
        for p in profiles:
            assert p.validate() == []

    def test_unknown_project_errors(self, agents_yaml: Path) -> None:
        with pytest.raises(ValueError, match="not in"):
            import_agents(agents_yaml, "no-such-project")

    def test_shared_drops_the_project_prefix(self, agents_yaml: Path) -> None:
        profiles = import_agents(agents_yaml, "project", shared=True)
        assert [p.name for p in profiles] == ["codebase-scout", "edge-case-finder"]
        for p in profiles:
            assert p.validate() == []


class TestCli:
    def test_dry_run_writes_nothing(self, agents_yaml: Path, tmp_path: Path) -> None:
        from gameplan.cli import main

        profiles_dir = tmp_path / "profiles"
        rc = main([
            "import-agents", str(agents_yaml), "--project", "project",
            "--dry-run", "--profiles-dir", str(profiles_dir),
        ])
        assert rc == 0
        assert not profiles_dir.exists() or list(profiles_dir.glob("*.yaml")) == []

    def test_import_writes_and_skips_existing(self, agents_yaml: Path, tmp_path: Path) -> None:
        from gameplan.cli import main

        profiles_dir = tmp_path / "profiles"
        rc = main([
            "import-agents", str(agents_yaml), "--project", "project",
            "--profiles-dir", str(profiles_dir),
        ])
        assert rc == 0
        assert (profiles_dir / "project-codebase-scout.yaml").is_file()
        # Second run skips (no --force) and still exits 0.
        rc2 = main([
            "import-agents", str(agents_yaml), "--project", "project",
            "--profiles-dir", str(profiles_dir),
        ])
        assert rc2 == 0
