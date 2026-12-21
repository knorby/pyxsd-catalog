"""Direct JSON and schema-backed XML Pandoc AST validation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

import pytest

from pandoc_fixtures import PANDOC_COMPONENT_ID, stored_pandoc_grammar
from pyxsd.catalog import Catalog, ResourceCache, VerifiedResourceStore
from pyxsd.xdm import XdmDocument, as_xdm
from pyxsd.xslt.runtime.builder import build_result_tree
from pyxsd_catalog.pandoc import PandocAstError, PandocXmlValidator, validate_ast_version

XML_AST = b'<Pandoc api-version="1,23"><meta/><blocks><Para>Hello</Para></blocks></Pandoc>'
JSON_AST = {"pandoc-api-version": [1, 23], "meta": {}, "blocks": []}


@pytest.fixture(scope="module")
def grammar_bytes(tmp_path_factory):
    catalog = Catalog.discover()
    store = VerifiedResourceStore(ResourceCache(tmp_path_factory.mktemp("pandoc-grammar")))
    return stored_pandoc_grammar(catalog, store)


def xml_tree(payload=XML_AST, source_name="source.xml"):
    return XdmDocument.parse(payload, source_name=source_name)


def test_validate_ast_version_accepts_matching_versions():
    assert validate_ast_version(JSON_AST) == "1.23"
    assert validate_ast_version(JSON_AST, "1.23") == "1.23"


@pytest.mark.parametrize(
    ("ast", "message"),
    [
        ([], "Pandoc AST must be a JSON object"),
        ({}, "non-empty integer 'pandoc-api-version' array"),
        ({"pandoc-api-version": []}, "non-empty integer 'pandoc-api-version' array"),
        ({"pandoc-api-version": [True]}, "non-empty integer 'pandoc-api-version' array"),
        ({"pandoc-api-version": [-1]}, "non-empty integer 'pandoc-api-version' array"),
        ({"pandoc-api-version": [1.0]}, "non-empty integer 'pandoc-api-version' array"),
        ({"pandoc-api-version": "1.23"}, "non-empty integer 'pandoc-api-version' array"),
        (
            {"pandoc-api-version": [1, 23], "meta": []},
            "requires a 'meta' object and a 'blocks' array",
        ),
        (
            {"pandoc-api-version": [1, 23], "meta": {}, "blocks": {}},
            "requires a 'meta' object and a 'blocks' array",
        ),
    ],
)
def test_validate_ast_version_rejects_invalid_structure(ast, message):
    with pytest.raises(PandocAstError, match=message) as caught:
        validate_ast_version(ast)
    assert isinstance(caught.value, ValueError)


def test_validate_ast_version_rejects_expected_mismatch():
    with pytest.raises(PandocAstError, match=r"1\.23.*2\.0"):
        validate_ast_version(JSON_AST, "2.0")


def test_xml_validator_accepts_matching_document_and_versions(grammar_bytes):
    validator = PandocXmlValidator.from_bytes(grammar_bytes)
    assert validator.validate(xml_tree()) == ("1,23", "1.23")
    assert validator.validate(xml_tree(), "1.23") == ("1,23", "1.23")


def test_xml_validator_rejects_declared_version_mismatch(grammar_bytes):
    validator = PandocXmlValidator.from_bytes(grammar_bytes)
    with pytest.raises(PandocAstError, match=r"source\.xml/Pandoc\[1\]/@api-version \(byte 0\)"):
        validator.validate(xml_tree(), "2.0")


@pytest.mark.parametrize(
    ("payload", "message"),
    [
        (
            b"<wrong/>",
            r"source\.xml/wrong\[1\] \(byte 0\): XML AST requires an unnamespaced Pandoc root",
        ),
        (
            b'<Pandoc xmlns="urn:wrong" api-version="1,23"><meta/><blocks/></Pandoc>',
            r"source\.xml/\{urn:wrong\}Pandoc\[1\].*unnamespaced Pandoc",
        ),
    ],
)
def test_xml_validator_rejects_wrong_root(grammar_bytes, payload, message):
    validator = PandocXmlValidator.from_bytes(grammar_bytes)
    with pytest.raises(PandocAstError, match=message) as caught:
        validator.validate(xml_tree(payload))
    assert isinstance(caught.value, ValueError)


@pytest.mark.parametrize("content", ["empty", "multiple-roots", "outside-text"])
def test_xml_validator_requires_one_root_and_no_outside_text(grammar_bytes, content):
    root = XdmDocument.parse(XML_AST).root_element
    nodes = {
        "empty": (),
        "multiple-roots": (root, root),
        "outside-text": (*as_xdm("content outside the root"), root),
    }
    validator = PandocXmlValidator.from_bytes(grammar_bytes)
    with pytest.raises(PandocAstError, match=r"<result>.*one XML root and no outside text"):
        validator.validate(build_result_tree(nodes[content]))


def test_xml_validator_reports_official_schema_issue_location(grammar_bytes):
    validator = PandocXmlValidator.from_bytes(grammar_bytes, schema_id=PANDOC_COMPONENT_ID)
    payload = b'<Pandoc api-version="1,23">\n<meta/><blocks><Invalid/></blocks></Pandoc>'
    with pytest.raises(PandocAstError) as caught:
        validator.validate(xml_tree(payload))
    message = str(caught.value)
    assert "source.xml/Pandoc[1]/blocks[1]/Invalid[1]" in message
    assert "(byte " in message
    assert PANDOC_COMPONENT_ID in message
    assert "violates schema" in message


def test_xml_validator_caller_supplied_grammar_does_not_claim_official_identity(grammar_bytes):
    validator = PandocXmlValidator.from_bytes(grammar_bytes)
    payload = b'<Pandoc api-version="1,23">\n<meta/><blocks><Invalid/></blocks></Pandoc>'
    with pytest.raises(PandocAstError) as caught:
        validator.validate(xml_tree(payload))
    message = str(caught.value)
    assert "source.xml/Pandoc[1]/blocks[1]/Invalid[1]" in message
    assert "violates schema" in message
    assert PANDOC_COMPONENT_ID not in message
    assert "caller-supplied" in message

    with pytest.raises(PandocAstError) as load_error:
        PandocXmlValidator.from_bytes(b"not a valid RELAX NG grammar")
    assert PANDOC_COMPONENT_ID not in str(load_error.value)
    with pytest.raises(PandocAstError) as explicit_error:
        PandocXmlValidator.from_bytes(
            b"not a valid RELAX NG grammar", schema_id=PANDOC_COMPONENT_ID
        )
    assert PANDOC_COMPONENT_ID in str(explicit_error.value)


def test_xml_validator_missing_api_version_is_location_aware_not_key_error():
    validator = PandocXmlValidator.from_bytes(b"start = element Pandoc { empty }")
    with pytest.raises(PandocAstError) as caught:
        validator.validate(xml_tree(b"<Pandoc/>"))
    assert not isinstance(caught.value, KeyError)
    message = str(caught.value)
    assert "source.xml/Pandoc[1]/@api-version (byte 0)" in message
    assert "missing" in message and "api-version" in message


def test_xml_validator_rejects_invalid_api_version_format(grammar_bytes):
    validator = PandocXmlValidator.from_bytes(grammar_bytes)
    payload = XML_AST.replace(b"1,23", b"invalid")
    with pytest.raises(PandocAstError, match=r"source\.xml/Pandoc\[1\]/@api-version") as caught:
        validator.validate(xml_tree(payload))
    assert "invalid api-version" in str(caught.value)


def test_xml_validator_reports_grammar_load_failure():
    with pytest.raises(PandocAstError, match=r"could not load Pandoc XML AST schema") as caught:
        PandocXmlValidator.from_bytes(b"not a valid RELAX NG grammar")
    assert caught.value.__cause__ is not None


def test_xml_validator_requires_grammar_bytes():
    with pytest.raises(TypeError, match="bytes"):
        PandocXmlValidator.from_bytes("not bytes")  # type: ignore[arg-type]


def test_xml_validator_serializes_concurrent_validation(grammar_bytes):
    validator = PandocXmlValidator.from_bytes(grammar_bytes)
    trees = [xml_tree() for _ in range(8)]
    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(validator.validate, trees))
    assert results == [("1,23", "1.23")] * len(trees)
