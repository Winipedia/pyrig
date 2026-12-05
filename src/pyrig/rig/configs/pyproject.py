"""Generation and validation of the project's `pyproject.toml` file."""

import platform
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal, cast, override

from packaging.version import Version
from pyrig_runtime.rig.cli import main

from pyrig.core.iterate import deep_sorted_dict
from pyrig.core.packaging import (
    VersionConstraint,
    canonicalize_requirements,
    leveled_version,
    requirement_exists,
)
from pyrig.core.resources import (
    resource_content,
    resource_name_from_func,
)
from pyrig.rig import resources
from pyrig.rig.configs.base.config_file import ConfigFile
from pyrig.rig.configs.base.toml import TOMLConfigFile
from pyrig.rig.configs.community.license import LicenseConfigFile
from pyrig.rig.configs.dead_code import DeadCodeCheckerConfigFile
from pyrig.rig.configs.package_init import PackageInitConfigFile
from pyrig.rig.tools.base.tool import Tool
from pyrig.rig.tools.dependencies.checker import DependencyChecker
from pyrig.rig.tools.docs.builder import DocsBuilder
from pyrig.rig.tools.language.spelling import SpellChecker
from pyrig.rig.tools.linting.dead_code import DeadCodeChecker
from pyrig.rig.tools.linting.python import PythonLinter
from pyrig.rig.tools.linting.yaml import YAMLLinter
from pyrig.rig.tools.packages.manager import PackageManager
from pyrig.rig.tools.testing.project import ProjectTester
from pyrig.rig.tools.typing.checker import TypeChecker
from pyrig.rig.tools.version_control.controller import VersionController
from pyrig.rig.tools.version_control.remote.controller import (
    RemoteVersionController,
)


class PyprojectConfigFile(TOMLConfigFile):
    """The project's `pyproject.toml` file, derived from live project state.

    The required configuration structure is assembled from project metadata,
    dependencies, build system settings, and tool configuration rather than
    hard-coded, so it always reflects the current state of the project and its
    registered tools. Individual pieces of the structure can be customized by
    overriding the corresponding accessor method in a subclass.
    """

    @override
    def dependencies(
        self,
    ) -> Iterable[type[ConfigFile[Any]]]:
        """Return config files required before validating `pyproject.toml`.

        Returns:
            Direct `ConfigFile` dependencies for this file.
        """
        from pyrig.rig.configs.readme import ReadmeConfigFile  # noqa: PLC0415

        return (
            *super().dependencies(),
            ReadmeConfigFile,
            LicenseConfigFile,
            PackageInitConfigFile,
        )

    @override
    def merge_configs(self) -> dict[str, Any]:
        """Merge the required configuration structure.

        Returns:
            The merged configuration structure.
        """
        configs = super().merge_configs()
        self.merge_build_system_requires(configs)
        return configs

    @override
    def parent_path(self) -> Path:
        """Return the project root directory."""
        return Path()

    @override
    def removable(self) -> bool:
        """Return `False` to prevent removal of the `pyproject.toml` file."""
        return False

    @override
    def stem(self) -> str:
        """Return `"pyproject"`."""
        return "pyproject"

    @override
    def validate(self) -> bool:
        """Validate the config file, then add missing project dependencies.

        Returns:
            `True` if this file and its config file dependencies were already
            correct and no project dependencies needed to be added; `False`
            if this file or one of its config file dependencies was updated,
            or project dependencies were added.
        """
        correct = super().validate()
        dependencies = self.add_additional_dependencies()
        return correct and not dependencies

    @override
    def _configs(self) -> dict[str, Any]:
        """Assemble the required `pyproject.toml` structure from live project state.

        Returns:
            Nested dict matching the expected `pyproject.toml` structure.
        """
        # pyproject.toml sometimes has info other config files need and vice versa.
        # to avoid local imports of PyprojectConfigFile spread across the project
        # we centralize local imports of the other config files here.
        from pyrig.rig.configs.readme import ReadmeConfigFile  # noqa: PLC0415

        return {
            "project": {
                "name": PackageManager.I.project_name(),
                "version": self.project_version(),
                "description": self.project_description(),
                "readme": ReadmeConfigFile.I.path().as_posix(),
                "requires-python": self.requires_python(),
                "license": LicenseConfigFile.I.spdx_identifier(),
                "license-files": [LicenseConfigFile.I.path().as_posix()],
                "authors": self.authors_configs(),
                "maintainers": self.maintainers_configs(),
                "dependencies": [],
                "urls": deep_sorted_dict(self.url_configs()),
                "scripts": {
                    PackageManager.I.project_name(): (
                        f"{main.__name__}:{main.main.__name__}"
                    ),
                },
            },
            "dependency-groups": {
                "dev": [],
            },
            "build-system": {
                "requires": PackageManager.I.build_system_requires(),
                "build-backend": PackageManager.I.build_backend(),
            },
            "tool": deep_sorted_dict(self.tool_configs()),
        }

    def first_supported_python_version(self) -> Version:
        """Return the minimum Python version required by the project.

        Returns:
            Lowest inclusive Python version supported by the project.

        Raises:
            LookupError: If the requires-python constraint has no lower bound.
        """
        lower = VersionConstraint(self.requires_python()).find_lower_inclusive()
        if lower is None:
            msg = "lower bound for python version is required"
            raise LookupError(msg)
        return lower

    def latest_possible_python_version(
        self,
        level: Literal["major", "minor", "micro"] = "minor",
    ) -> Version:
        """Return the highest Python version allowed by the requires-python constraint.

        When the constraint has no upper bound (e.g., `">=3.10"`), falls back to
        the latest known stable Python release.

        Args:
            level: Precision of the returned version. Defaults to `"minor"`
                (e.g., `Version("3.11")` rather than `Version("3.11.5")`).

        Returns:
            The highest allowed Python version at the requested precision level.
        """
        return leveled_version(
            VersionConstraint(self.requires_python()).find_upper_inclusive(
                default=self.latest_python_version(level=level),
            ),
            level,
        )

    def supported_python_versions(self) -> tuple[Version, ...]:
        """Return all Python minor versions within the requires-python range.

        The upper end of an unbounded range is capped at the latest known
        stable Python release.

        Returns:
            Tuple of Version objects, one per supported minor version, in
            ascending order.
        """
        return VersionConstraint(self.requires_python()).version_range(
            level="minor",
            upper_default=self.latest_python_version(level="minor"),
        )

    def add_additional_dependencies(self) -> tuple[str, ...]:
        """Add missing runtime and development project dependencies.

        Compares the project's runtime dependencies against
        `Tool.subclasses_runtime_dependencies()` and its development
        dependencies against `Tool.subclasses_dev_dependencies()`. Adds
        missing entries via the package manager, synchronizes the environment,
        then reloads and rewrites the file.

        Returns:
            The dependencies that were added, empty if none were missing.
        """
        current_dependencies = self.project_dependencies()
        dependencies = tuple(
            dependency
            for dependency in Tool.subclasses_runtime_dependencies()
            if not requirement_exists(dependency, current_dependencies)
        )

        current_dev_dependencies = self.project_dev_dependencies()
        dev_dependencies = tuple(
            dependency
            for dependency in Tool.subclasses_dev_dependencies()
            if not requirement_exists(dependency, current_dev_dependencies)
        )
        if dependencies:
            PackageManager.I.add_args(*dependencies).run()
        if dev_dependencies:
            PackageManager.I.add_group_dev_args(*dev_dependencies).run()
        if dependencies or dev_dependencies:
            PackageManager.I.install_dependencies().run()
            self.load.cache_clear()
            self.dump(self.load())

        return (*dependencies, *dev_dependencies)

    def authors_configs(self) -> list[dict[str, Any]]:
        """Assemble the required `authors` section of `pyproject.toml`."""
        return self.maintainers_configs()

    def latest_python_version(
        self,
        level: Literal["major", "minor", "micro"] = "minor",
    ) -> Version:
        """Return the latest known stable Python version.

        Args:
            level: Precision of the returned version. Defaults to `"minor"`
                (e.g., `Version("3.14")`).

        Returns:
            Latest stable Python version at the requested precision level.
        """
        return leveled_version(
            Version(
                resource_content(
                    resource_name_from_func(self.latest_python_version),
                    resources,
                ).strip(),
            ),
            level,
        )

    def merge_build_system_requires(self, configs: dict[str, Any]) -> None:
        """Set `build-system.requires` in `configs` to the canonical value.

        Overwrites any existing value; this key is never left as-is or
        merged with what the file already had.

        Args:
            configs: The configuration structure to update. Modified in-place.
        """
        configs["build-system"]["requires"] = PackageManager.I.build_system_requires()

    def project_description(self) -> str:
        """Read the project description from `pyproject.toml`.

        Returns:
            Description string from `pyproject.toml`. Defaults to uv's initial
            scaffold value, `"Add your description here"`, if absent.
        """
        return cast(
            "str",
            self.safe_load()
            .get("project", {})
            .get("description", "Add your description here"),
        )

    def project_version(self) -> str:
        """Read the project version from `pyproject.toml`.

        Returns:
            Version string from `pyproject.toml`, or `"0.1.0"` if absent
            (matching uv's initial scaffold value).
        """
        return cast("str", self.safe_load().get("project", {}).get("version", "0.1.0"))

    def requires_python(self) -> str:
        """Read the requires-python constraint from `pyproject.toml`.

        If the field is absent, defaults to a lower-bound specifier requiring
        at least the currently running Python version (e.g., `">=3.12"` for
        Python 3.12).

        Returns:
            PEP 440 version specifier string (e.g., `">=3.13"`).
        """
        return cast(
            "str",
            self.safe_load()
            .get("project", {})
            .get(
                "requires-python",
                f">={
                    leveled_version(
                        Version(platform.python_version()),
                        level='minor',
                    )
                }",
            ),
        )

    def tool_configs(self) -> dict[str, Any]:
        """Assemble the required `tool` section of `pyproject.toml`.

        Starts from whatever `tool` configuration already exists on disk,
        then layers each managed tool's required configuration on top.

        Returns:
            The existing `tool` section merged with the managed tools'
            required configuration.
        """
        return {
            **self.tool_section(),
            DependencyChecker.I.config_name(): {
                "root": PackageManager.I.source_root().as_posix(),
                "per_rule_ignores": {
                    "DEP002": sorted(
                        set(
                            canonicalize_requirements(
                                Tool.subclasses_runtime_dependencies(),
                            ),
                        ),
                    ),
                },
            },
            DeadCodeChecker.I.config_name(): {
                "paths": sorted(
                    (
                        PackageManager.I.source_root().as_posix(),
                        DeadCodeCheckerConfigFile.I.path().as_posix(),
                    ),
                ),
            },
            ProjectTester.I.config_name(): {
                "testpaths": [ProjectTester.I.package_root().as_posix()],
                "addopts": sorted(ProjectTester.I.additional_args()),
                "filterwarnings": ["error"],
                "strict": True,
            },
            PythonLinter.I.config_name(): {
                "lint": {
                    "select": ["ALL"],
                    "ignore": ["CPY001"],  # spellchecker:disable-line
                    "per-file-ignores": {
                        f"{ProjectTester.I.package_name()}/**/*.py": ["S101"],
                    },
                    "pydocstyle": {"convention": PythonLinter.I.pydocstyle()},
                },
                "format": {
                    "docstring-code-format": True,
                },
            },
            SpellChecker.I.config_name(): {
                "default": {
                    "extend-ignore-re": [
                        "(?m)^.*spellchecker:disable-line.*$",
                        "(?m)^.*spellchecker:disable-next-line.*\n.*",
                    ],
                    "locale": "en-us",
                },
            },
            TypeChecker.I.config_name(): {
                "rules": {
                    "all": "error",
                },
            },
            YAMLLinter.I.config_name(): {
                "lint": {
                    "strict": True,
                    "rules": {
                        "ALL": "enable",
                        "key-ordering": "disable",
                        "yaml-directive": "disable",
                    },
                },
            },
        }

    def url_configs(self) -> dict[str, Any]:
        """Assemble the required `urls` section of `pyproject.toml`."""
        return {
            "Changelog": RemoteVersionController.I.releases_url(),
            "Documentation": DocsBuilder.I.documentation_url(),
            "Homepage": RemoteVersionController.I.repo_url(),
            "Issues": RemoteVersionController.I.issues_url(),
            "Source": RemoteVersionController.I.repo_url(),
        }

    def maintainers_configs(self) -> list[dict[str, Any]]:
        """Assemble the required `maintainers` section of `pyproject.toml`."""
        return [
            {
                "name": self.maintainer_name(),
                "email": self.maintainer_email(),
            },
        ]

    def project_dependencies(self) -> list[str]:
        """Read the project's runtime dependencies from `pyproject.toml`.

        Returns:
            List of dependency strings from `pyproject.toml`, or an empty list
            if absent.
        """
        return cast(
            "list[str]",
            self.safe_load().get("project", {}).get("dependencies", []),
        )

    def project_dev_dependencies(self) -> list[str]:
        """Read the project's development dependencies from `pyproject.toml`.

        Returns:
            List of dependency strings from `dependency-groups.dev`, or an empty
            list if that section is absent.
        """
        return cast(
            "list[str]",
            self.safe_load().get("dependency-groups", {}).get("dev", []),
        )

    def tool_section(self) -> dict[str, Any]:
        """Read the `tool` section from `pyproject.toml`.

        Returns:
            Dict of tool configurations from `pyproject.toml`, or an empty dict
            if that section is absent.
        """
        return self.safe_load().get("tool", {})

    def maintainer_email(self) -> str:
        """Return the first maintainer's email.

        Returns:
            The first maintainer's email.
        """
        return self.first_maintainer()["email"]

    def maintainer_name(self) -> str:
        """Return the first maintainer's name.

        Returns:
            The first maintainer's name.
        """
        return self.first_maintainer()["name"]

    def first_maintainer(self) -> dict[str, str]:
        """Return the first maintainer.

        Returns:
            The first entry returned by `maintainers()`.
        """
        return self.maintainers()[0]

    def maintainers(self) -> list[dict[str, str]]:
        """Read maintainers from `pyproject.toml`.

        Returns:
            Existing entries unchanged, or defaults if the list is missing or empty.
        """
        return (
            cast(
                "list[dict[str, str]]",
                self.safe_load().get("project", {}).get("maintainers", []),
            )
            or self.default_maintainers()
        )

    def default_maintainers(self) -> list[dict[str, str]]:
        """Get the default maintainers list.

        Returns:
            List containing the default maintainer's information.
        """
        return [self.default_maintainer()]

    def default_maintainer(self) -> dict[str, str]:
        """Get the default maintainer information.

        Returns:
            Dictionary containing the name and email derived from version control.
        """
        return {
            "name": VersionController.I.default_repo_owner(),
            "email": VersionController.I.email(),
        }
