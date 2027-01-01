import sys
from hashlib import sha256
from io import BytesIO

import pytest

from commonmark.fixtures import INVALID, NS, VALID
from pyxsd.catalog import Catalog

PREFIX = "catalog:pyxsd-catalog"
SCHEMA_ID = f"{PREFIX}/schema/commonmark-gfm@1"
FORMAT_ID = f"{PREFIX}/format/commonmark@1"


@pytest.fixture(scope="module")
def schema_source():
    return Catalog.discover().schema_source(SCHEMA_ID)


@pytest.fixture(scope="module")
def schema(schema_source):
    return schema_source.compile()


def test_schema_source_is_pinned_and_compiles_without_parser_imports(schema_source, schema):
    catalog = Catalog.discover()
    record = catalog.get(SCHEMA_ID)
    resource = catalog.get(f"{PREFIX}/resource/commonmark-gfm-rnc@1")
    before = {name for name in ("markdown_it", "linkify_it") if name in sys.modules}
    (resolved,) = schema_source.fetch()
    assert record.language == "rnc"
    assert NS in catalog.get(FORMAT_ID).root_namespaces
    assert tuple(str(ref.to_id()) for ref in record.suggested_for) == (FORMAT_ID,)
    assert tuple(str(ref.to_id()) for ref in catalog.get(FORMAT_ID).suggested_schemas) == (
        SCHEMA_ID,
    )
    assert resource.path == "commonmark/assets/commonmark-gfm.rnc"
    data = resolved.read_bytes()
    assert sha256(data).hexdigest() == resource.sha256
    assert len(data) == resource.byte_size
    assert schema.parse(BytesIO(VALID[0])).is_valid
    assert {name for name in ("markdown_it", "linkify_it") if name in sys.modules} == before


@pytest.mark.parametrize("xml", VALID)
def test_commonmark_schema_accepts_conforming_documents(schema, xml):
    assert schema.parse(BytesIO(xml)).is_valid


@pytest.mark.parametrize("xml", INVALID)
def test_commonmark_schema_rejects_invalid_documents(schema, xml):
    assert not schema.parse(BytesIO(xml)).is_valid
