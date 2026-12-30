"""ProfileLoader — load Profile YAML files from a directory."""

from __future__ import annotations

from pathlib import Path

from gameplan.profile import Profile


DEFAULT_PROFILES_DIR = Path("~/.gameplan/profiles").expanduser()


class ProfileLoader:
    """Load Profile YAML files. Throws ProfileNotFound / InvalidProfile."""

    def __init__(self, profiles_dir: Path = DEFAULT_PROFILES_DIR):
        self.profiles_dir = profiles_dir

    def load(self, name: str) -> Profile:
        """Load profile `name` from <dir>/<name>.yaml. Validates."""
        path = self.profiles_dir / f"{name}.yaml"
        if not path.exists():
            raise ProfileNotFound(f"profile not found: {name} at {path}")
        profile = Profile.from_yaml(path)
        errors = profile.validate()
        if errors:
            raise InvalidProfile(f"profile {name!r} invalid: {errors}")
        return profile

    def load_all(self) -> dict[str, Profile]:
        """Load every profile in the directory. Validates each.

        If any profile is invalid, raises InvalidProfile. Callers
        that want partial loading should iterate manually.
        """
        result: dict[str, Profile] = {}
        if not self.profiles_dir.exists():
            return result
        for path in sorted(self.profiles_dir.glob("*.yaml")):
            name = path.stem
            profile = Profile.from_yaml(path)
            errors = profile.validate()
            if errors:
                raise InvalidProfile(f"profile {name!r} invalid: {errors}")
            result[name] = profile
        return result

    def list_names(self) -> list[str]:
        """Sorted list of profile basenames (without .yaml)."""
        if not self.profiles_dir.exists():
            return []
        return sorted(p.stem for p in self.profiles_dir.glob("*.yaml"))

    def save(self, profile: Profile) -> None:
        """Write profile to <dir>/<name>.yaml."""
        self.profiles_dir.mkdir(parents=True, exist_ok=True)
        path = self.profiles_dir / f"{profile.name}.yaml"
        path.write_text(profile.to_yaml())


class ProfileNotFound(FileNotFoundError):
    """Raised when a profile YAML is not found at the expected path."""
    pass


class InvalidProfile(ValueError):
    """Raised when a profile YAML is found but fails validate()."""
    pass
