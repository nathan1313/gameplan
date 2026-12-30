"""PlanLoader — load Gameplan YAML files from a directory."""

from __future__ import annotations

from pathlib import Path

from gameplan.plan import Gameplan


DEFAULT_PLANS_DIR = Path("~/.gameplan/plans").expanduser()


class PlanLoader:
    """Load Gameplan YAML files. Throws PlanNotFound."""

    def __init__(self, plans_dir: Path = DEFAULT_PLANS_DIR):
        self.plans_dir = plans_dir

    def load(self, name: str) -> Gameplan:
        """Load plan `name` from <dir>/<name>.yaml.

        Structural validation happens here (step IDs unique, fields
        present). Cross-reference validation against registered
        steps and profiles happens at execution time when the
        runner has the registries available.
        """
        path = self.plans_dir / f"{name}.yaml"
        if not path.exists():
            raise PlanNotFound(f"plan not found: {name} at {path}")
        return Gameplan.from_yaml(path)

    def load_path(self, path: Path) -> Gameplan:
        """Load plan from an explicit path."""
        if not path.exists():
            raise PlanNotFound(f"plan not found at {path}")
        return Gameplan.from_yaml(path)

    def list_names(self) -> list[str]:
        """Sorted list of plan basenames (without .yaml)."""
        if not self.plans_dir.exists():
            return []
        return sorted(p.stem for p in self.plans_dir.glob("*.yaml"))

    def save(self, plan: Gameplan) -> None:
        """Write plan to <dir>/<plan.name>.yaml."""
        self.plans_dir.mkdir(parents=True, exist_ok=True)
        path = self.plans_dir / f"{plan.name}.yaml"
        path.write_text(plan.to_yaml())


class PlanNotFound(FileNotFoundError):
    """Raised when a gameplan YAML is not found at the expected path."""
    pass
