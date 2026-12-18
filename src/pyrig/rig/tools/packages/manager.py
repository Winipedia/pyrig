"""Wrapper for the project's package manager and source of its layout conventions."""

import re
from pathlib import Path
from typing import Any, override

from pyrig_runtime.core.strings import kebab_to_snake_case, snake_to_kebab_case

from pyrig.core.subprocesses import Args
from pyrig.rig.tools.base.hooks import VersionControlHookTool
from pyrig.rig.tools.base.tool import Group
from pyrig.rig.tools.version_control.hooks.manager import VersionControlHookManager


class PackageManager(VersionControlHookTool):
    """`uv` package manager wrapper and source of the project's layout conventions.

    Beyond the `*_args` methods that build commands for `uv`, this also exposes
    environment-variable settings and the project's name, package name, source
    layout, and build system configuration, since those follow conventions the
    package manager defines.

    Subclass and override `build_system_requires` and `build_backend` to use a
    different build back-end, `source_root` for a different project layout, and
    `dev_dependencies` if the package manager itself must be installed as a
    project dependency rather than assumed already present on the system.
    """

    @override
    def dev_dependencies(self) -> tuple[str, ...]:
        """Return an empty tuple: uv is a system-level tool, not a dev dependency."""
        return ()

    @override
    def group(self) -> str:
        """Return `Group.TOOLING`."""
        return Group.TOOLING

    @override
    def hooks(self) -> tuple[dict[str, Any], ...]:
        """Return the dependency update, install, and audit hooks."""
        return (
            self.update_dependencies_hook(),
            self.install_dependencies_hook(),
            self.audit_dependencies_hook(),
        )

    @override
    def image_url(self) -> str:
        """Return the uv badge image URL."""
        return "https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/uv/main/assets/badge/v0.json"

    @override
    def link_url(self) -> str:
        """Return the URL of the uv project page."""
        return "https://github.com/astral-sh/uv"

    @override
    def name(self) -> str:
        """Return `'uv'`."""
        return "uv"

    @override
    def version_control_ignore_patterns(self) -> tuple[str, ...]:
        """Return ignore patterns for the virtual environment and distribution."""
        return (
            *super().version_control_ignore_patterns(),
            self.venv_dir().as_posix(),
            f"{self.dist_dir().as_posix()}/",
        )

    def add_group_dev_args(self, *args: str) -> Args:
        """Construct `Args` for adding packages to the dev dependency group.

        Args:
            *args: Package names or additional `uv add` flags.

        Returns:
            Args for `uv add --group=dev <args...>`.
        """
        return self.add_group_args(*args, group="dev")

    def build_args(self, *args: str) -> Args:
        """Construct `Args` for `uv build`.

        Args:
            *args: Additional arguments for the build command.

        Returns:
            Args for `uv build <args...>`.
        """
        return self.args("build", *args)

    def build_system_requires(self) -> list[str]:
        """Return `["uv-build"]` for the `[build-system].requires` field.

        Override this alongside `build_backend` if the project uses a
        different build back-end, for example `["poetry-core"]` for Poetry or
        `["hatchling"]` for Hatch.
        """
        return [snake_to_kebab_case(self.build_backend())]

    def lock_file_pattern(self) -> str:
        r"""Return a regex matching only the package manager's lock file.

        Returns:
            A regex anchored to the lock file's path, e.g. `^uv\.lock$`.
        """
        return rf"^{re.escape(self.lock_file().as_posix())}$"

    def package_root(self) -> Path:
        """Return the directory where the importable package lives.

        Relative to the project root, e.g. `src/my_project`.
        """
        return self.source_root() / self.package_name()

    def production_environment(self) -> dict[str, str]:
        """Return environment settings for a preinstalled production environment.

        The settings are:

        - `PATH`: Prepend the configured environment's `bin` directory.
        - `UV_COMPILE_BYTECODE=1`: Compile Python files to bytecode during sync.
        - `UV_LOCKED=1`: Fail sync if the lockfile is missing or out of date.
        - `UV_NO_EDITABLE=1`: Install the project and editable dependencies
          as non-editable packages.
        - `UV_NO_GROUP=dev`: Exclude the dev dependency group, which must exist.
        - `UV_NO_SYNC=1`: Prevent `uv run` from syncing automatically.

        Sync before running. `UV_NO_SYNC` implies frozen mode, so `uv run`
        does not check the lockfile or apply the installation settings above.
        """
        return {
            **self.env_var_path(),
            **self.env_var_compile_bytecode(),
            **self.env_var_locked(),
            **self.env_var_no_editable(),
            **self.env_var_no_group_dev(),
            **self.env_var_no_install(),
        }

    def remove_group_dev_args(self, *args: str) -> Args:
        """Construct `Args` for removing packages from the dev dependency group.

        Args:
            *args: Package names or additional `uv remove` flags.

        Returns:
            Args for `uv remove --group=dev <args...>`.
        """
        return self.remove_group_args(*args, group="dev")

    def run_args(self, *args: str) -> Args:
        """Construct `Args` for `uv run`.

        Args:
            *args: Command and arguments to run.

        Returns:
            Args for `uv run <args...>`.
        """
        return self.args("run", *args)

    def version_short_args(self, *args: str) -> Args:
        """Construct `Args` for reading the current project version as a bare string.

        Args:
            *args: Additional arguments for the version command.

        Returns:
            Args for `uv version --short <args...>`.
        """
        return self.version_args("--short", *args)

    def add_group_args(self, *args: str, group: str) -> Args:
        """Construct `Args` for adding packages to a dependency group.

        Args:
            *args: Package names or additional `uv add` flags.
            group: The dependency group to add to.

        Returns:
            Args for `uv add --group=<group> <args...>`.
        """
        return self.add_args(f"--group={group}", *args)

    def audit_dependencies_hook(self) -> dict[str, Any]:
        """Return the hook metadata for auditing installed dependencies.

        Runs after `install_dependencies_hook`, since auditing requires the
        dependencies to already be present.

        Returns:
            Hook metadata dict for `uv audit`.
        """
        return VersionControlHookManager.I.local_hook(
            self.audit_dependencies,
            priority=VersionControlHookManager.I.deprioritize(
                self.install_dependencies_hook(),
            ),
            stages=["post-checkout", "post-merge", "post-rewrite", "pre-push"],
            pass_filenames=False,
            always_run=True,
        )

    def build_backend(self) -> str:
        """Return `"uv_build"` for the `[build-system].build-backend` field.

        Override this alongside `build_system_requires` if the project uses a
        different build back-end.
        """
        return "uv_build"

    def dist_dir(self) -> Path:
        """Return the relative directory where distribution artifacts are stored."""
        return Path("dist")

    def env_var_compile_bytecode(self) -> dict[str, str]:
        """Return `{"UV_COMPILE_BYTECODE": "1"}`."""
        return {self.env_var_name_compile_bytecode(): "1"}

    def env_var_locked(self) -> dict[str, str]:
        """Return `{"UV_LOCKED": "1"}`."""
        return {self.env_var_name_locked(): "1"}

    def env_var_no_editable(self) -> dict[str, str]:
        """Return `{"UV_NO_EDITABLE": "1"}`."""
        return {self.env_var_name_no_editable(): "1"}

    def env_var_no_group_dev(self) -> dict[str, str]:
        """Return `{"UV_NO_GROUP": "dev"}`."""
        return self.env_var_no_group("dev")

    def env_var_no_install(self) -> dict[str, str]:
        """Return `{"UV_NO_SYNC": "1"}`."""
        return {self.env_var_name_no_install(): "1"}

    def env_var_path(self) -> dict[str, str]:
        """Return `PATH` with the virtual environment's `bin` directory prepended."""
        path_var = self.env_var_name_path()
        venv_bin_dir = self.venv_bin_dir().as_posix()
        return {
            path_var: f"{venv_bin_dir}:${{{path_var}}}",
        }

    def lock_file(self) -> Path:
        """Return `Path("uv.lock")`, relative to the project root."""
        return Path("uv.lock")

    def package_name(self) -> str:
        """Return the importable Python package name.

        Given a project named `my-project`, returns `my_project`.
        """
        return kebab_to_snake_case(self.project_name())

    def remove_group_args(self, *args: str, group: str) -> Args:
        """Construct `Args` for removing packages from a dependency group.

        Args:
            *args: Package names or additional `uv remove` flags.
            group: The dependency group to remove from.

        Returns:
            Args for `uv remove --group=<group> <args...>`.
        """
        return self.remove_args(f"--group={group}", *args)

    def source_root(self) -> Path:
        """Return `Path("src")`."""
        return Path("src")

    def version_args(self, *args: str) -> Args:
        """Construct `Args` for `uv version`.

        Args:
            *args: Additional arguments for the version command.

        Returns:
            Args for `uv version <args...>`.
        """
        return self.args("version", *args)

    def add_args(self, *args: str) -> Args:
        """Construct `Args` for `uv add`.

        Args:
            *args: Package names or additional `uv add` flags.

        Returns:
            Args for `uv add <args...>`.
        """
        return self.args("add", *args)

    def audit_dependencies(self) -> Args:
        """Return the `Args` this hook's entry runs.

        Returns:
            Args for `uv audit`.
        """
        return self.audit_args()

    def env_var_name_compile_bytecode(self) -> str:
        """Return the `uv` environment variable name for bytecode compilation."""
        return "UV_COMPILE_BYTECODE"

    def env_var_name_locked(self) -> str:
        """Return the `uv` environment variable name for locked operations."""
        return "UV_LOCKED"

    def env_var_name_no_editable(self) -> str:
        """Return the `uv` environment variable name for non-editable installs."""
        return "UV_NO_EDITABLE"

    def env_var_name_no_install(self) -> str:
        """Return the `uv` environment variable name for disabling sync."""
        return "UV_NO_SYNC"

    def env_var_name_path(self) -> str:
        """Return the environment variable name for the executable search path."""
        return "PATH"

    def env_var_no_group(self, group: str) -> dict[str, str]:
        """Return an environment-variable mapping to exclude a group.

        Args:
            group: The dependency group to exclude.

        Returns:
            A dictionary mapping `UV_NO_GROUP` to the group name.
        """
        return {self.env_var_name_no_group(): group}

    def install_dependencies_hook(self) -> dict[str, Any]:
        """Return the hook metadata for installing dependencies.

        Runs after `update_dependencies_hook`, since installing on `pre-push`
        should reflect the lock file it just refreshed.

        Returns:
            Hook metadata dict for `uv sync`.
        """
        return VersionControlHookManager.I.local_hook(
            self.install_dependencies,
            priority=VersionControlHookManager.I.deprioritize(
                self.update_dependencies_hook(),
            ),
            stages=["post-checkout", "post-merge", "post-rewrite", "pre-push"],
            pass_filenames=False,
            always_run=True,
        )

    def project_name(self) -> str:
        """Return the project name, taken from the current working directory's name.

        By convention this matches the `[project] name` field in
        `pyproject.toml`.
        """
        return Path.cwd().name

    def remove_args(self, *args: str) -> Args:
        """Construct `Args` for `uv remove`.

        Args:
            *args: Package names or additional `uv remove` flags.

        Returns:
            Args for `uv remove <args...>`.
        """
        return self.args("remove", *args)

    def venv_bin_dir(self) -> Path:
        """Return the virtual environment's `bin` directory."""
        return self.venv_dir() / "bin"

    def audit_args(self, *args: str) -> Args:
        """Construct `Args` for `uv audit`.

        Args:
            *args: Additional arguments for the audit command.

        Returns:
            Args for `uv audit <args...>`.
        """
        return self.args("audit", *args)

    def env_var_name_no_group(self) -> str:
        """Return the `uv` environment variable name for excluding groups."""
        return "UV_NO_GROUP"

    def install_dependencies(self) -> Args:
        """Return the `Args` this hook's entry runs.

        Returns:
            Args for `uv sync`.
        """
        return self.install_dependencies_args()

    def update_dependencies_hook(self) -> dict[str, Any]:
        """Return the hook metadata for upgrading locked dependency versions.

        Only runs on `pre-push`, since upgrading the lockfile is a mutating,
        network-dependent operation.

        Returns:
            Hook metadata dict for `uv lock --upgrade`.
        """
        return VersionControlHookManager.I.local_hook(
            self.update_dependencies,
            priority=0,
            stages=["pre-push"],
            pass_filenames=False,
            always_run=True,
        )

    def venv_dir(self) -> Path:
        """Return `Path(".venv")`, the project virtual-environment directory."""
        return Path(".venv")

    def install_dependencies_args(self, *args: str) -> Args:
        """Construct `Args` for `uv sync`.

        Synchronizes the environment to match the lock file exactly,
        installing and removing packages as needed.

        Args:
            *args: Additional arguments for the sync command.

        Returns:
            Args for `uv sync <args...>`.
        """
        return self.args("sync", *args)

    def update_dependencies(self) -> Args:
        """Return the `Args` this hook's entry runs.

        Returns:
            Args for `uv lock --upgrade`.
        """
        return self.update_dependencies_args()

    def update_dependencies_args(self, *args: str) -> Args:
        """Construct `Args` for upgrading all locked dependency versions.

        Updates the lock file only; it does not install anything.

        Args:
            *args: Additional arguments for the lock command.

        Returns:
            Args for `uv lock --upgrade <args...>`.
        """
        return self.args("lock", "--upgrade", *args)
