"""Utilities for Python package requirements and versions."""

from collections.abc import Iterable, Iterator
from typing import Literal, overload

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import Version


def canonicalize_requirements(requirements: Iterable[str]) -> Iterator[str]:
    """Yield canonical distribution names from requirements in input order.

    Extras, version constraints, URLs, and markers are omitted. Duplicate
    names are preserved.

    Args:
        requirements: Distribution requirement strings.

    Yields:
        Canonical distribution names.
    """
    return (
        canonicalize_name(Requirement(requirement).name) for requirement in requirements
    )


def leveled_version(
    version: Version,
    level: Literal["major", "minor", "micro"],
) -> Version:
    """Truncate a version to the specified precision level.

    Args:
        version: The version to truncate.
        level: Precision level:
            - `"major"`: Keep only the major component (e.g., `"3.11.5"` → `"3"`).
            - `"minor"`: Keep major and minor (e.g., `"3.11.5"` → `"3.11"`).
            - `"micro"`: Return the version unchanged.

    Returns:
        The version at the specified precision. Pre-release and other suffixes
        are stripped for `"major"` and `"minor"`.
    """
    if level == "major":
        return Version(f"{version.major}")
    if level == "minor":
        return Version(f"{version.major}.{version.minor}")
    return version


def requirement_exists(requirement: str, requirements: Iterable[str]) -> bool:
    """Return whether an existing requirement covers the requested extras.

    Distribution and extra names are normalized. Existing extras may include
    more than requested; version constraints are not compared. Environment
    markers must match.

    Args:
        requirement: Requirement to look for.
        requirements: Existing requirement strings.

    Returns:
        Whether an existing requirement covers the requested name and extras.
    """
    requested = Requirement(requirement)
    name = canonicalize_name(requested.name)
    extras = {canonicalize_name(extra) for extra in requested.extras}
    for existing in map(Requirement, requirements):
        if (
            canonicalize_name(existing.name) == name
            and existing.marker == requested.marker
            and extras <= {canonicalize_name(extra) for extra in existing.extras}
        ):
            return True
    return False


class VersionConstraint:
    """Parsed PEP 440 version constraint with normalized bounds.

    Parses a specifier string such as `">=3.8,<3.12"` and normalizes its `>=`,
    `>`, `<=`, and `<` specifiers into a single inclusive lower bound and a
    single exclusive upper bound:

    - Exclusive lower bounds (`>`) are converted to inclusive form:
      `">3.7.0"` → `">=3.7.1"`.
    - Inclusive upper bounds (`<=`) are converted to exclusive form:
      `"<=3.11.5"` → `"<3.11.6"`.
    - When multiple lower or upper bounds are present, the most restrictive is used.
    - A bound produced by conversion keeps only its major, minor, and micro
      release segments; any pre-release, post-release, development, or local
      version segment is dropped.

    Specifiers using other operators (`==`, `!=`, `~=`, `===`) do not contribute
    to either bound, though they still constrain which versions the parsed
    specifier set matches.

    Attributes:
        constraint (str): The original constraint string as provided.
        spec (str): The constraint with surrounding quotes and whitespace stripped.
        sset (SpecifierSet): Parsed `SpecifierSet` from the `packaging` library.
        lowers_inclusive (tuple[Version, ...]): All lower bounds in inclusive form,
            including exclusive bounds converted via micro increment.
        lowers_exclusive (tuple[Version, ...]): Lower bounds originally written as
            exclusive (`>`), before conversion.
        lowers_exclusive_to_inclusive (tuple[Version, ...]): Exclusive lower bounds
            converted to inclusive by incrementing the micro component.
        uppers_inclusive (tuple[Version, ...]): Upper bounds originally written as
            inclusive (`<=`), before conversion.
        uppers_exclusive (tuple[Version, ...]): All upper bounds in exclusive form,
            including inclusive bounds converted via micro increment.
        uppers_inclusive_to_exclusive (tuple[Version, ...]): Inclusive upper bounds
            converted to exclusive by incrementing the micro component.
        lower_inclusive (Version | None): The effective inclusive lower bound
            (maximum of all normalized lower bounds), or `None` if unspecified.
        upper_exclusive (Version | None): The effective exclusive upper bound
            (minimum of all normalized upper bounds), or `None` if unspecified.

    Examples:
        >>> vc = VersionConstraint(">=3.8,<3.12")
        >>> vc.find_lower_inclusive()
        <Version('3.8')>
        >>> vc.version_range(level="minor")
        (<Version('3.8')>, <Version('3.9')>, <Version('3.10')>, <Version('3.11')>)
    """

    def __init__(self, constraint: str) -> None:
        """Parse `constraint` and derive the class's normalized bound attributes."""
        self.constraint = constraint
        self.spec = self.constraint.strip().strip('"').strip("'")
        self.sset = SpecifierSet(self.spec)

        self.lowers_inclusive = tuple(
            Version(s.version) for s in self.sset if s.operator == ">="
        )
        self.lowers_exclusive = tuple(
            Version(s.version) for s in self.sset if s.operator == ">"
        )
        self.lowers_exclusive_to_inclusive = tuple(
            Version(f"{v.major}.{v.minor}.{v.micro + 1}") for v in self.lowers_exclusive
        )
        self.lowers_inclusive = (
            self.lowers_inclusive + self.lowers_exclusive_to_inclusive
        )
        self.uppers_inclusive = tuple(
            Version(s.version) for s in self.sset if s.operator == "<="
        )
        self.uppers_exclusive = tuple(
            Version(s.version) for s in self.sset if s.operator == "<"
        )
        self.uppers_inclusive_to_exclusive = tuple(
            Version(f"{v.major}.{v.minor}.{v.micro + 1}") for v in self.uppers_inclusive
        )
        self.uppers_exclusive = (
            self.uppers_inclusive_to_exclusive + self.uppers_exclusive
        )
        self.upper_exclusive = (
            min(self.uppers_exclusive) if self.uppers_exclusive else None
        )
        self.lower_inclusive = (
            max(self.lowers_inclusive) if self.lowers_inclusive else None
        )

    def version_range(
        self,
        level: Literal["major", "minor", "micro"] = "major",
        lower_default: str | Version | None = None,
        upper_default: str | Version | None = None,
    ) -> tuple[Version, ...]:
        """Enumerate versions at the given precision within the constraint's bounds.

        When the bounds fall within a single major version, the result is every
        version at the requested precision, between the lower and upper bound,
        that the constraint actually matches (so, for example, `!=` exclusions
        are absent). When the bounds span more than one major version, the
        result is not an exhaustive enumeration: only a subset of minor (and
        micro) values, derived from the lower and upper bounds' own digits, is
        produced for each major.

        Args:
            level: Granularity of version increments. Defaults to `"major"`.
                - `"major"`: (e.g., `3`, `4`, `5`).
                - `"minor"`: (e.g., `3.8`, `3.9`, `3.10`).
                - `"micro"`: (e.g., `3.8.1`, `3.8.2`).
            lower_default: Fallback inclusive lower bound when the constraint
                provides none. Accepts a version string (e.g., `"3.8"`)
                or a `Version` object.
            upper_default: Fallback inclusive upper bound when the constraint provides
                none. Accepts a version string or `Version` object.

        Returns:
            A tuple of `Version` objects satisfying the constraint, sorted ascending.
            Empty if the constraint excludes every candidate at this precision.

        Raises:
            RuntimeError: If the constraint and defaults together fail to yield a
                lower bound, or fail to yield an upper bound.

        Examples:
            >>> vc = VersionConstraint(">=3.8,<3.12")
            >>> vc.version_range(level="minor")
            (<Version('3.8')>, <Version('3.9')>, <Version('3.10')>, <Version('3.11')>)
            >>> vc = VersionConstraint(">=3.10.1,<=3.10.3")
            >>> vc.version_range(level="micro")
            (<Version('3.10.1')>, <Version('3.10.2')>, <Version('3.10.3')>)
        """
        lower = self.find_lower_inclusive(lower_default)
        upper = self.find_upper_inclusive(upper_default)

        if lower is None or upper is None:
            msg = "defaults must be provided for unbounded directions of the constraint"
            raise RuntimeError(msg)

        major_level, minor_level, micro_level = range(3)
        level_int = {"major": major_level, "minor": minor_level, "micro": micro_level}[
            level
        ]
        lower_as_tuple = (lower.major, lower.minor, lower.micro)
        upper_as_tuple = (upper.major, upper.minor, upper.micro)

        versions: list[list[int]] = []
        for major in range(
            lower_as_tuple[major_level],
            upper_as_tuple[major_level] + 1,
        ):
            version = [major]

            minor_lower_og, minor_upper_og = (
                lower_as_tuple[minor_level],
                upper_as_tuple[minor_level],
            )
            diff = minor_upper_og - minor_lower_og
            minor_lower = minor_lower_og if diff >= 0 else 0
            minor_upper = minor_upper_og if diff >= 0 else minor_lower_og + abs(diff)
            for minor in range(
                minor_lower,
                minor_upper + 1,
            ):
                if len(version) > minor_level:
                    version.pop()

                version.append(minor)

                micro_lower_og, micro_upper_og = (
                    lower_as_tuple[micro_level],
                    upper_as_tuple[micro_level],
                )
                diff = micro_upper_og - micro_lower_og
                micro_lower = micro_lower_og if diff >= 0 else 0
                micro_upper = (
                    micro_upper_og if diff >= 0 else micro_lower_og + abs(diff)
                )
                for micro in range(
                    micro_lower,
                    micro_upper + 1,
                ):
                    version.append(micro)
                    versions.append(version[: level_int + 1])
                    version.pop()
        version_versions = sorted({Version(".".join(map(str, v))) for v in versions})
        return tuple(v for v in version_versions if self.sset.contains(v))

    @overload
    def find_lower_inclusive(self, default: str | Version) -> Version: ...
    @overload
    def find_lower_inclusive(self, default: None = None) -> Version | None: ...
    def find_lower_inclusive(
        self,
        default: str | Version | None = None,
    ) -> Version | None:
        """Return the effective inclusive lower bound of the constraint.

        Exclusive lower bounds (`>`) are normalized to inclusive form.

        Args:
            default: Inclusive lower bound to use when the constraint specifies none.
                Accepts a version string (e.g., `"3.8"`) or a `Version` object.

        Returns:
            The inclusive lower bound as a `Version`, or `None` if no lower
            bound exists and no default was provided.

        Examples:
            >>> vc = VersionConstraint(">=3.8,<3.12")
            >>> vc.find_lower_inclusive()
            <Version('3.8')>
            >>> vc = VersionConstraint(">3.7.5,<3.12")
            >>> vc.find_lower_inclusive()
            <Version('3.7.6')>
            >>> vc = VersionConstraint("<3.12")
            >>> vc.find_lower_inclusive() is None
            True
            >>> vc.find_lower_inclusive("3.8")
            <Version('3.8')>
        """
        if self.lower_inclusive is not None:
            return self.lower_inclusive
        if default is None:
            return None
        return Version(str(default))

    @overload
    def find_upper_inclusive(self, default: str | Version) -> Version: ...
    @overload
    def find_upper_inclusive(self, default: None = None) -> Version | None: ...
    def find_upper_inclusive(
        self,
        default: str | Version | None = None,
    ) -> Version | None:
        """Return the inclusive upper bound of the constraint.

        The inclusive form of the exclusive upper bound (`<`):

        - `micro > 0`: `"<3.12.5"` → `"<=3.12.4"`.
        - `micro == 0` and `minor > 0`: `"<3.12.0"` → `"<=3.11"`.
        - `micro == 0` and `minor == 0`: `"<4.0.0"` → `"<=3"`.

        The result always has only major, minor, and micro components: any
        pre-release, post-release, development, or local segment on the
        exclusive bound is dropped.

        Args:
            default: Inclusive upper bound to use when the constraint specifies no
                upper bound. Accepts a version string or `Version` object.

        Returns:
            The inclusive upper bound as a `Version`, or `None` if no upper
            bound exists and no default was provided.

        Examples:
            >>> vc = VersionConstraint(">=3.8,<3.12.5")
            >>> vc.find_upper_inclusive()
            <Version('3.12.4')>
            >>> vc = VersionConstraint(">=3.8,<3.12.0")
            >>> vc.find_upper_inclusive()
            <Version('3.11')>
            >>> vc = VersionConstraint(">=2.8,<3.0.0")
            >>> vc.find_upper_inclusive()
            <Version('2')>
        """
        if default is None:
            upper_exclusive = self.find_upper_exclusive()
        else:
            default = Version(str(default))
            default = Version(f"{default.major}.{default.minor}.{default.micro + 1}")
            upper_exclusive = self.find_upper_exclusive(default)
        if upper_exclusive is None:
            return None

        major, minor, micro = (
            upper_exclusive.major,
            upper_exclusive.minor,
            upper_exclusive.micro,
        )
        if micro != 0:
            return Version(f"{major}.{minor}.{micro - 1}")
        if minor != 0:
            return Version(f"{major}.{minor - 1}")
        return Version(f"{major - 1}")

    @overload
    def find_upper_exclusive(self, default: str | Version) -> Version: ...
    @overload
    def find_upper_exclusive(self, default: None = None) -> Version | None: ...
    def find_upper_exclusive(
        self,
        default: str | Version | None = None,
    ) -> Version | None:
        """Return the effective exclusive upper bound of the constraint.

        Inclusive upper bounds (`<=`) are normalized to exclusive form.

        Args:
            default: Exclusive upper bound to use when the constraint specifies none.
                Accepts a version string (e.g., `"3.12"`) or a `Version` object.

        Returns:
            The exclusive upper bound as a `Version`, or `None` if no upper
            bound exists and no default was provided.

        Examples:
            >>> vc = VersionConstraint(">=3.8,<3.12")
            >>> vc.find_upper_exclusive()
            <Version('3.12')>
            >>> vc = VersionConstraint(">=3.8,<=3.11.5")
            >>> vc.find_upper_exclusive()
            <Version('3.11.6')>
            >>> vc = VersionConstraint(">=3.8")
            >>> vc.find_upper_exclusive() is None
            True
            >>> vc.find_upper_exclusive("3.12")
            <Version('3.12')>
        """
        if self.upper_exclusive is not None:
            return self.upper_exclusive
        if default is None:
            return None
        return Version(str(default))
