"""module."""

from collections.abc import Iterator

import pytest
from hypothesis import given
from hypothesis import strategies as st
from packaging.version import Version

from pyrig.core.packaging import (
    VersionConstraint,
    canonicalize_requirements,
    leveled_version,
    requirement_exists,
)


def test_canonicalize_requirements() -> None:
    """Yield normalized names lazily, preserving input order and duplicates."""
    requirements = iter(
        [
            "Reflex[db]>=0.11",
            "My_Package.Name[extra]; python_version >= '3.12'",
            "reflex",
            "My_Package @ https://example.com/package.whl",
        ],
    )
    names = canonicalize_requirements(requirements)

    assert isinstance(names, Iterator)
    assert list(names) == ["reflex", "my-package-name", "reflex", "my-package"]
    assert list(names) == []
    assert list(canonicalize_requirements([])) == []


def test_leveled_version() -> None:
    """Test method."""
    version = Version("3.8.1")
    new_version = leveled_version(version, "major")
    expected = Version("3")
    assert new_version == expected

    assert str(new_version) == "3"

    new_version = leveled_version(version, "minor")
    expected = Version("3.8")
    assert new_version == expected

    assert str(new_version) == "3.8"

    new_version = leveled_version(version, "micro")
    expected = Version("3.8.1")
    assert new_version == expected


@pytest.mark.parametrize(
    ("requirement", "requirements", "expected"),
    [
        ("reflex[db]", ["reflex>=0.11"], False),
        ("reflex[db]", ["reflex[db]>=0.11"], True),
        ("reflex", ["reflex[db]>=0.11"], True),
        ("reflex[db]", ["reflex[db,other]>=0.11"], True),
        ("reflex[db]", ["reflex[other]>=0.11"], False),
        ("Foo.Bar[DB_extra]", ["foo-bar[db-extra,other]>=1"], True),
        ("reflex[db]", [], False),
        ("reflex; python_version < '3.12'", ["reflex"], False),
        (
            "reflex; python_version < '3.12'",
            ["reflex>=1; python_version < '3.12'"],
            True,
        ),
    ],
)
def test_requirement_exists(
    requirement: str,
    requirements: list[str],
    *,
    expected: bool,
) -> None:
    """Compare names, extras, and markers independently of versions."""
    assert requirement_exists(requirement, requirements) is expected


@given(lower_minor=st.integers(min_value=0, max_value=20), span=st.integers(1, 10))
def test_version_range_enumerates_bounded_minor_versions(
    lower_minor: int,
    span: int,
) -> None:
    """Test bounded same-major constraints across generated minor versions."""
    upper_minor = lower_minor + span
    constraint = VersionConstraint(f">=3.{lower_minor},<3.{upper_minor}")
    expected = tuple(Version(f"3.{minor}") for minor in range(lower_minor, upper_minor))

    assert constraint.version_range(level="minor") == expected


class TestVersionConstraint:
    """Test class."""

    def test___init__(self) -> None:
        """Test method."""
        constraint = ">=3.8, <3.12"
        version_constraint = VersionConstraint(constraint)
        assert version_constraint.constraint == constraint, (
            f"Expected {constraint}, got {version_constraint.constraint}"
        )

    def test_find_lower_inclusive(self) -> None:
        """Test method."""
        constraint = ">=3.8, <3.12"
        version_constraint = VersionConstraint(constraint)
        lower = version_constraint.find_lower_inclusive()
        expected = "3.8"
        assert str(lower) == expected, f"Expected {expected}, got {lower}"

        constraint = ">3.8, <3.12"
        version_constraint = VersionConstraint(constraint)
        lower = version_constraint.find_lower_inclusive()
        expected = "3.8.1"
        assert str(lower) == expected, f"Expected {expected}, got {lower}"

        constraint = "<3.12"
        version_constraint = VersionConstraint(constraint)
        lower = version_constraint.find_lower_inclusive()
        assert lower is None, f"Expected None, got {lower}"
        lower = version_constraint.find_lower_inclusive("3.8")
        expected = "3.8"
        assert str(lower) == expected, f"Expected {expected}, got {lower}"

    def test_find_upper_exclusive(self) -> None:
        """Test method."""
        constraint = ">=3.8, <3.12"
        version_constraint = VersionConstraint(constraint)
        upper = version_constraint.find_upper_exclusive()
        expected = "3.12"
        assert str(upper) == expected
        constraint = ">=3.8, <=3.12"
        version_constraint = VersionConstraint(constraint)
        upper = version_constraint.find_upper_exclusive()
        expected = "3.12.1"
        assert str(upper) == expected

        constraint = ">=3.8"
        version_constraint = VersionConstraint(constraint)
        upper = version_constraint.find_upper_exclusive()
        assert upper is None, f"Expected None, got {upper}"
        upper = version_constraint.find_upper_exclusive("3.12")
        expected = "3.12"
        assert str(upper) == expected

    def test_find_upper_inclusive(self) -> None:
        """Test method."""
        constraint = ">=3.8, <3.12"
        version_constraint = VersionConstraint(constraint)
        upper = version_constraint.find_upper_inclusive()
        expected = "3.11"
        assert str(upper) == expected
        constraint = ">=3.8, <=3.12"
        version_constraint = VersionConstraint(constraint)
        upper = version_constraint.find_upper_inclusive()
        expected = "3.12.0"
        assert str(upper) == expected
        constraint = ">=3.8, <3.12.1"
        version_constraint = VersionConstraint(constraint)
        upper = version_constraint.find_upper_inclusive()
        expected = "3.12.0"
        assert str(upper) == expected

        constraint = ">=3.8"
        version_constraint = VersionConstraint(constraint)
        upper = version_constraint.find_upper_inclusive()
        assert upper is None, f"Expected None, got {upper}"

        constraint = ">=2.8, <3.12.0"
        version_constraint = VersionConstraint(constraint)
        upper = version_constraint.find_upper_inclusive()
        expected = "3.11"
        assert str(upper) == expected

        constraint = ">=2.8, <3.0.0"
        version_constraint = VersionConstraint(constraint)
        upper = version_constraint.find_upper_inclusive()
        expected = "2"
        assert str(upper) == expected

    def test_version_range(self) -> None:
        """Test method."""
        constraint = ">=3, <3.12"
        version_constraint = VersionConstraint(constraint)
        versions = version_constraint.version_range(level="major")
        expected = (Version("3"),)
        assert versions == expected
        versions = version_constraint.version_range(level="minor")
        expected = tuple(
            Version(x)
            for x in [
                "3.0",
                "3.1",
                "3.2",
                "3.3",
                "3.4",
                "3.5",
                "3.6",
                "3.7",
                "3.8",
                "3.9",
                "3.10",
                "3.11",
            ]
        )
        assert versions == expected
        constraint = ">=3.8.2, <3.9.6"
        version_constraint = VersionConstraint(constraint)
        versions = version_constraint.version_range(level="micro")
        expected = tuple(
            Version(x)
            for x in [
                "3.8.2",
                "3.8.3",
                "3.8.4",
                "3.8.5",
                "3.9.2",
                "3.9.3",
                "3.9.4",
                "3.9.5",
            ]
        )
        assert versions == expected

        constraint = ">=3.12"
        version_constraint = VersionConstraint(constraint)
        versions = version_constraint.version_range(
            level="minor",
            upper_default="3.14.0",
        )
        expected = tuple(Version(x) for x in ["3.12", "3.13", "3.14"])
        assert versions == expected

        # what if the micro or minor is smaller in lower than upper
        # but the minor or major is larger
        constraint = ">=3.12, <4.1"
        version_constraint = VersionConstraint(constraint)
        versions = version_constraint.version_range(level="minor")
        expected = tuple(
            Version(x)
            for x in [
                "3.12",
                "3.13",
                "3.14",
                "3.15",
                "3.16",
                "3.17",
                "3.18",
                "3.19",
                "3.20",
                "3.21",
                "3.22",
                "3.23",
                "3.24",
                "4.0",
            ]
        )
        assert versions == expected

        constraint = ">=3.11.7, <3.12.2"
        version_constraint = VersionConstraint(constraint)
        versions = version_constraint.version_range(level="micro")
        expected = tuple(
            Version(x)
            for x in [
                "3.11.7",
                "3.11.8",
                "3.11.9",
                "3.11.10",
                "3.11.11",
                "3.11.12",
                "3.11.13",
                "3.12.0",
                "3.12.1",
            ]
        )
        assert versions == expected

        # make so that find_lower_inclusive and find_upper_inclusive return both None
        constraint = "<3.12"
        version_constraint = VersionConstraint(constraint)
        with pytest.raises(RuntimeError):
            version_constraint.version_range(level="minor")

        constraint = ">=2.1, <5.3"
        version_constraint = VersionConstraint(constraint)
        versions = version_constraint.version_range(level="major")
        expected = tuple(Version(x) for x in ["3", "4", "5"])
        assert versions == expected

        versions = version_constraint.version_range(level="minor")
        expected = tuple(
            Version(x)
            for x in [
                "2.1",
                "2.2",
                "3.1",
                "3.2",
                "4.1",
                "4.2",
                "5.1",
                "5.2",
            ]
        )
        assert versions == expected

        constraint = ">=2.4.1, <3.4.1"
        version_constraint = VersionConstraint(constraint)
        versions = version_constraint.version_range(level="micro")
        expected = tuple(
            Version(x)
            for x in [
                "2.4.1",
                "2.4.2",
                "3.4.0",
            ]
        )
        assert versions == expected

        constraint = ">=2.1, <2.4"
        version_constraint = VersionConstraint(constraint)
        assert version_constraint.version_range(level="major") == ()
