"""Independent source-declaration readers and contribution-cost regression probes."""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from source_inventory import (
    declared_entry_points,
    example_notices,
    family_names,
    family_notices,
    formula_ids,
    manifest_revisions,
    manifests,
    record_ids,
    record_owners,
)

ROOT = Path(__file__).resolve().parents[2]
PACKAGE = ROOT / "src" / "pyxsd_catalog"


def _copy_package(tmp_path: Path) -> Path:
    destination = tmp_path / "pyxsd_catalog"
    shutil.copytree(PACKAGE, destination, ignore=shutil.ignore_patterns("__pycache__"))
    return destination


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_backend_metadata_follows_project_not_fixture_lists(tmp_path):
    from source_inventory import backend_extras

    _write(
        tmp_path / "pyproject.toml",
        '[project.optional-dependencies]\nwidget-engine = ["widget-distribution>=2"]\n',
    )
    assert backend_extras(tmp_path) == {"widget-engine": ["widget-distribution>=2"]}


def test_requirement_extra_must_be_declared(tmp_path):
    from source_inventory import assert_requirement_extras, backend_extras

    package = _copy_package(tmp_path)
    _write(
        package / "probe" / "manifests" / "providers" / "probe.toml",
        """catalog_version = 1
manifest_id = "probe/provider"
namespace = "pyxsd-catalog"
manifest_revision = "1"
[providers.probe]
revision = "1"
[requirements.misspelled]
revision = "1"
layer = "python"
kind = "extra"
requires = { distribution = "pyxsd-catalog", extra = "html5lb" }
""",
    )
    with pytest.raises(AssertionError, match="html5lb"):
        assert_requirement_extras(package, set(backend_extras(ROOT)))


@pytest.mark.parametrize("extra", ["pdf", "xrechnung", "pandoc", "resvg", "invoice-bundle", "all"])
def test_backend_policy_rejects_format_family_tool_and_aggregate_extras(extra):
    from source_inventory import assert_backend_extra_names

    with pytest.raises(AssertionError, match=extra):
        assert_backend_extra_names({extra}, {"pdf", "xrechnung", "invoice"})


def test_package_members_tracks_nested_files_without_python_caches(tmp_path):
    from source_inventory import package_members

    package = tmp_path / "pyxsd_catalog"
    _write(package / "__init__.py", "")
    _write(package / "widget" / "operations.py", "")
    _write(package / "widget" / "assets" / "data.xml", "<data/>")
    _write(package / "widget" / "__pycache__" / "operations.pyc", "cache")
    assert package_members(package) == {
        "__init__.py",
        "widget/operations.py",
        "widget/assets/data.xml",
    }


def test_package_member_comparison_reports_missing_and_unowned_files(tmp_path):
    from source_inventory import assert_package_members

    package = tmp_path / "pyxsd_catalog"
    _write(package / "__init__.py", "")
    _write(package / "widget" / "operations.py", "")
    with pytest.raises(AssertionError, match=r"widget/operations\.py"):
        assert_package_members(package, {"__init__.py", "widget/unowned.xml"})
    with pytest.raises(AssertionError, match=r"widget/unowned\.xml"):
        assert_package_members(
            package, {"__init__.py", "widget/operations.py", "widget/unowned.xml"}
        )


def test_unpinned_package_asset_is_rejected(tmp_path):
    from source_inventory import assert_declared_assets

    package = tmp_path / "pyxsd_catalog"
    _write(
        package / "widget" / "manifests" / "format.toml",
        'catalog_version = 1\nnamespace = "pyxsd-catalog"\n'
        'manifest_id = "widget/format"\nmanifest_revision = "1"\n',
    )
    _write(package / "widget" / "assets" / "unowned.xml", "<data/>")
    with pytest.raises(AssertionError, match=r"widget/assets/unowned\.xml"):
        assert_declared_assets(package)


def test_root_manifest_is_rejected(tmp_path):
    package = tmp_path / "pyxsd_catalog"
    _write(
        package / "manifests/format.toml",
        'catalog_version = 1\nnamespace = "pyxsd-catalog"\n'
        'manifest_id = "format"\nmanifest_revision = "1"\n',
    )
    with pytest.raises(AssertionError, match=r"manifests/format\.toml"):
        manifests(package)


@pytest.mark.parametrize(
    ("relative", "table"),
    [
        ("widget/manifests/publication.toml", "[formats.widget]"),
        ("widget/manifests/providers/edge.toml", "[transforms.edge]"),
        ("widget/manifests/transforms/nested/edge.toml", "[transforms.edge]"),
        ("widget/manifests/format.toml", '[resources.bad]\npath = "other/assets/data.xml"'),
    ],
)
def test_distribution_rejects_unowned_or_mixed_roles(tmp_path, relative, table):
    package = tmp_path / "pyxsd_catalog"
    _write(
        package / relative,
        'catalog_version = 1\nnamespace = "pyxsd-catalog"\n'
        'manifest_id = "widget/test"\nmanifest_revision = "1"\n' + table + '\nrevision = "1"\n',
    )
    with pytest.raises(AssertionError, match="widget/manifests"):
        manifests(package)


def test_nested_roles_and_logical_identity(tmp_path):
    package = tmp_path / "pyxsd_catalog"
    _write(
        package / "probe/manifests/transforms/probe-out.toml",
        'catalog_version = 1\nnamespace = "pyxsd-catalog"\n'
        'manifest_id = "probe/original"\nmanifest_revision = "1"\n'
        '[transforms.probe-out]\nrevision = "1"\n',
    )
    _write(
        package / "probe/manifests/profiles/probe-1.2.toml",
        'catalog_version = 1\nnamespace = "pyxsd-catalog"\n'
        'manifest_id = "probe/profiles/probe-1.2"\nmanifest_revision = "1"\n'
        '[profiles."probe-1.2"]\nrevision = "1"\n',
    )
    found = manifests(package)
    assert found["probe/manifests/transforms/probe-out.toml"]["manifest_id"] == "probe/original"
    assert found["probe/manifests/profiles/probe-1.2.toml"]["profiles"]["probe-1.2"]
    assert record_owners(package)["catalog:pyxsd-catalog/transform/probe-out@1"] == (
        "probe/manifests/transforms/probe-out.toml"
    )


def test_pure_manifest_move_retains_logical_identity(tmp_path):
    package = tmp_path / "pyxsd_catalog"
    original = package / "probe/manifests/providers/probe.toml"
    moved = package / "other/manifests/providers/probe.toml"
    text = (
        'catalog_version = 1\nnamespace = "pyxsd-catalog"\n'
        'manifest_id = "probe/provider"\nmanifest_revision = "1"\n'
        '[providers.probe]\nrevision = "1"\n'
    )
    _write(original, text)
    before = manifest_revisions(package)
    moved.parent.mkdir(parents=True)
    original.rename(moved)
    assert moved.read_text(encoding="utf-8") == text
    assert manifest_revisions(package) == before == {"probe/provider": "1"}


@pytest.mark.parametrize("duplicate", ["manifest", "record"])
def test_duplicate_id_reports_both_paths(tmp_path, duplicate):
    package = tmp_path / "pyxsd_catalog"
    first = package / "widget/manifests/format.toml"
    second = package / "other/manifests/format.toml"
    header = 'catalog_version = 1\nnamespace = "pyxsd-catalog"\nmanifest_revision = "1"\n'
    _write(first, header + 'manifest_id = "widget/format"\n[formats.widget]\nrevision = "1"\n')
    identity = "widget/format" if duplicate == "manifest" else "other/format"
    record = "other" if duplicate == "manifest" else "widget"
    _write(second, header + f'manifest_id = "{identity}"\n[formats.{record}]\nrevision = "1"\n')
    with pytest.raises(AssertionError) as exc:
        record_ids(package)
    assert str(first.relative_to(package)) in str(exc.value)
    assert str(second.relative_to(package)) in str(exc.value)


@pytest.mark.parametrize(
    "tables",
    [
        '[transforms.wrong]\nrevision = "1"\n',
        "",
        '[transforms.probe-out]\nrevision = "1"\n[formulas.other]\nrevision = "1"\n',
        '[transforms.probe-out]\nrevision = "1"\n[transforms.other]\nrevision = "1"\n',
    ],
)
def test_role_rejects_wrong_or_missing_primary_record(tmp_path, tables):
    package = tmp_path / "pyxsd_catalog"
    _write(
        package / "probe/manifests/transforms/probe-out.toml",
        'catalog_version = 1\nnamespace = "pyxsd-catalog"\n'
        'manifest_id = "probe/transforms/probe-out"\nmanifest_revision = "1"\n' + tables,
    )
    with pytest.raises(AssertionError, match="probe-out"):
        manifests(package)


def test_manifests_notices_examples_and_entry_points_follow_the_source_tree(tmp_path):
    package = _copy_package(tmp_path)
    original = manifests(package)
    assert len(original) > 1
    _write(
        package / "widget" / "manifests" / "format.toml",
        """catalog_version = 1
manifest_id = "widget/format"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[formats.widget]
revision = "1"
description = "Widget document."
representation = "xdm-document"
media_type = "application/vnd.example.widget+xml"
""",
    )
    _write(
        package / "widget" / "manifests" / "providers" / "widget.toml",
        """catalog_version = 1
manifest_id = "widget/providers/widget"
namespace = "pyxsd-catalog"
manifest_revision = "1"
[providers.widget]
revision = "1"
kind = "python"
distribution = "pyxsd-catalog"
entry_point = "widget"
capabilities = ["render.widget"]
""",
    )
    _write(
        package / "widget" / "manifests" / "formulas" / "widget-pdf.toml",
        """catalog_version = 1
manifest_id = "widget/formulas/widget-pdf"
namespace = "pyxsd-catalog"
manifest_revision = "1"
[formulas.widget-pdf]
revision = "1"
description = "Widget goal."
input = "format/widget@1"
output = "format/pdf@1"
guarantees = ["valid-widget"]
""",
    )
    _write(
        package / "widget" / "manifests" / "operations.toml",
        """catalog_version = 1
manifest_id = "widget/operations"
namespace = "pyxsd-catalog"
manifest_revision = "1"
[[extensions."pyxsd.bindings.v1".collections]]
name = "widget"
revision = "1"
target = "schema/widget@1"
binding = "rng"
supplier = "pyxsd-catalog"
implementation_revision = "1"
entry_point = "widget"
""",
    )
    _write(package / "widget" / "SOURCES.md", "Widget attribution.\n")
    _write(
        package / "extra-widget" / "manifests" / "format.toml",
        """catalog_version = 1
manifest_id = "extra-widget/format"
namespace = "pyxsd-catalog"
manifest_revision = "2"

[formats.extra-widget]
revision = "1"
description = "Shared widget."
representation = "binary"
media_type = "application/x-widget"
""",
    )
    source = manifests(package)
    assert set(source) - set(original) == {
        "extra-widget/manifests/format.toml",
        "widget/manifests/format.toml",
        "widget/manifests/providers/widget.toml",
        "widget/manifests/formulas/widget-pdf.toml",
        "widget/manifests/operations.toml",
    }
    assert family_names(package) == family_names(PACKAGE) | {"widget", "extra-widget"}
    assert manifest_revisions(package)["widget/format"] == "1"
    assert "catalog:pyxsd-catalog/formula/widget-pdf@1" in formula_ids(package)
    assert "catalog:pyxsd-catalog/format/widget@1" in record_ids(package)
    references = declared_entry_points(package)
    assert "widget" in references["pyxsd.providers"]
    assert "widget" in references["pyxsd.bindings"]
    assert "pyxsd_catalog/widget/SOURCES.md" in family_notices(package)

    examples = tmp_path / "examples"
    _write(examples / "widget" / "SOURCES.md", "Example attribution.\n")
    assert example_notices(examples, family_names(package)) == {examples / "widget" / "SOURCES.md"}
    _write(examples / "orphan" / "SOURCES.md", "Unknown family.\n")
    with pytest.raises(AssertionError):
        example_notices(examples, family_names(package))
    shutil.rmtree(examples / "orphan")
    (examples / "widget" / "SOURCES.md").write_text(" \n", encoding="utf-8")
    with pytest.raises(AssertionError):
        example_notices(examples, family_names(package))


@pytest.mark.parametrize(
    ("relative", "replace", "message"),
    [
        ("pdf/manifests/format.toml", 'namespace = "pyxsd-catalog"', "namespace"),
        ("widget/manifests/format.toml", 'manifest_id = "widget/format"', "manifest_id"),
        ("widget/manifests/format.toml", 'manifest_revision = "1"', "manifest_revision"),
        (
            "widget/manifests/format.toml",
            "[formats.widget]",
            "implementations",
        ),
    ],
)
def test_generic_manifest_invariants_reject_invalid_declarations(
    tmp_path, relative, replace, message
):
    package = _copy_package(tmp_path)
    manifest = package / relative
    if relative.startswith("widget/"):
        _write(
            manifest,
            """catalog_version = 1
manifest_id = "widget/format"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[formats.widget]
revision = "1"
description = "Widget."
representation = "binary"
media_type = "application/x-widget"
""",
        )
    text = manifest.read_text(encoding="utf-8")
    if message == "implementations":
        text = text.replace("[formats.widget]", "[implementations]\n[formats.widget]", 1)
    else:
        marker = replace.split(" = ")[0]
        replacement = {
            "namespace": 'namespace = "wrong"',
            "manifest_id": 'manifest_id = "../wrong"',
            "manifest_revision": 'manifest_revision = " "',
        }[message]
        lines = [
            replacement if line.startswith(marker + " =") else line for line in text.splitlines()
        ]
        text = "\n".join(lines) + "\n"
    manifest.write_text(text, encoding="utf-8")
    with pytest.raises((AssertionError, KeyError)):
        manifests(package)


def test_package_init_inside_manifests_is_rejected(tmp_path):
    package = _copy_package(tmp_path)
    _write(package / "manifests" / "__init__.py", '"""Not data-only."""\n')
    with pytest.raises(AssertionError, match="data-only"):
        manifests(package)


def test_pyproject_provider_and_binding_additions_are_source_derived(tmp_path):
    pyproject = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    pyproject = pyproject.replace(
        '[project.entry-points."pyxsd.providers"]\n',
        '[project.entry-points."pyxsd.providers"]\n'
        'widget = "pyxsd_catalog.widget.adapters.widget:provider"\n',
    ).replace(
        '[project.entry-points."pyxsd.bindings"]\n',
        '[project.entry-points."pyxsd.bindings"]\n'
        'widget = "pyxsd_catalog.widget.extensions:widget_extensions"\n',
    )
    _write(tmp_path / "pyproject.toml", pyproject)
    from source_inventory import entry_points

    points = entry_points(tmp_path)
    assert points["pyxsd.providers"]["widget"] == "pyxsd_catalog.widget.adapters.widget:provider"
    assert points["pyxsd.bindings"]["widget"] == "pyxsd_catalog.widget.extensions:widget_extensions"
    package = _copy_package(tmp_path / "source")
    _write(
        package / "widget" / "manifests" / "providers" / "widget.toml",
        """catalog_version = 1
manifest_id = "widget/providers/widget"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[providers.widget]
revision = "1"
kind = "python"
distribution = "pyxsd-catalog"
entry_point = "widget"
capabilities = ["render.widget"]
""",
    )
    _write(
        package / "widget" / "manifests" / "operations.toml",
        """catalog_version = 1
manifest_id = "widget/operations"
namespace = "pyxsd-catalog"
manifest_revision = "1"
[[extensions."pyxsd.bindings.v1".collections]]
name = "widget"
revision = "1"
target = "schema/widget@1"
binding = "rng"
supplier = "pyxsd-catalog"
implementation_revision = "1"
entry_point = "widget"
""",
    )
    declared = declared_entry_points(package)
    assert declared["pyxsd.providers"] == declared_entry_points(PACKAGE)["pyxsd.providers"] | {
        "widget"
    }
    assert declared["pyxsd.bindings"] == declared_entry_points(PACKAGE)["pyxsd.bindings"] | {
        "widget"
    }


def test_format_revision_bump_passes_focused_source_tests_in_a_temp_copy(tmp_path):
    mirrored = tmp_path / "mirror"
    shutil.copytree(
        PACKAGE,
        mirrored / "src" / "pyxsd_catalog",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    for relative in (
        "pyproject.toml",
        "tests/conftest.py",
        "tests/source_inventory.py",
        "tests/packaging/test_wheel_contents.py",
    ):
        target = mirrored / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(ROOT / relative, target)
    manifest = mirrored / "src" / "pyxsd_catalog" / "pdf" / "manifests" / "format.toml"
    text = re.sub(
        r'^manifest_revision = "[^"]+"$',
        'manifest_revision = "9999-12-31"',
        manifest.read_text(encoding="utf-8"),
        count=1,
        flags=re.M,
    )
    manifest.write_text(text, encoding="utf-8")
    _write(
        mirrored / "src/pyxsd_catalog/widget/manifests/format.toml",
        """catalog_version = 1
manifest_id = "widget/format"
namespace = "pyxsd-catalog"
manifest_revision = "1"

[formats.widget]
revision = "1"
description = "Widget interchange document."
representation = "binary"
media_type = "application/x-widget"
extensions = ["wdgt"]
""",
    )
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "tests/packaging/test_wheel_contents.py::test_bare_formats_have_independent_manifests_without_python",
        ],
        cwd=mirrored,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )
    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "1 passed" in completed.stdout, completed.stdout
