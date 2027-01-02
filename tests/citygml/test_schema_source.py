"""Installed CityGML discovery and declarative OASIS schema-source proofs.

These tests run against the installed ``pyxsd-catalog`` wheel and exercise the
declarative CityGML 2.0 schema record through the public
:class:`~pyxsd.catalog.SchemaSource` interface. After explicit
acquisition the default transport is replaced with an empty fake and archive
materialization is denied, so offline compilation proves that absolute legacy
CityGML, GML, W3C XML/XLink, and OASIS xAL URLs resolve through the declared
OASIS resolver while relative GML includes resolve against declared catalog
resource URLs with zero requests.
"""

from __future__ import annotations

import importlib.resources
import importlib.util
import inspect
import socket
import sys
import tempfile
from dataclasses import replace
from hashlib import sha256
from io import StringIO
from pathlib import Path
from types import SimpleNamespace

import pytest

import pyxsd_catalog
from pyxsd import HttpClientTransport, ParseModes, Schema
from pyxsd.catalog import (
    Catalog,
    CatalogResourcePolicy,
    FetchMode,
    FormatRecord,
    ManifestReader,
    PackageLocator,
    ResolvedArchive,
    ResourceCache,
    ResourceLimits,
    ResourceRecord,
    ResourceUnavailable,
    ResourceVerificationError,
    SchemaRecord,
    SchemaSource,
    VerifiedResourceStore,
    XmlCatalog,
    XmlCatalogResolver,
)
from pyxsd.remote import RemoteLimits, RemoteResourcePolicy
from pyxsd.resource_policy import ResourceData

MANIFESTS = Path(pyxsd_catalog.__file__).resolve().parent / "citygml" / "manifests"
NAMESPACE = "pyxsd-catalog"
ORIGINS = (
    "https://schemas.opengis.net",
    "https://www.w3.org",
    "https://docs.oasis-open.org",
)
SOURCE_BYTES = 80 * 1024 * 1024
MODE = ParseModes.NAMESPACED


ARCHIVE_URL = "https://schemas.opengis.net/citygml/citygml-2_0_0.zip"
ARCHIVE_SHA = "bc716b2578c16fde3de96587c8b0ff9302bb10ca244b384535a4bec4af587e62"
ARCHIVE_REVISION = "2012-03-09"
ARCHIVE_REVISION_TEXT = "archive dated 2012-03-09 (OGC CityGML 2.0, OGC 12-019)"
GML_REVISION = "2026-11-03"
GML_REVISION_TEXT = "server copy as of 2026-11-03 (content pinned by SHA-256)"
OGC_LICENSE = (
    "OGC copyright notice (Copyright (c) 2012 Open Geospatial Consortium); "
    "no SPDX identifier is published"
)
GML_LICENSE = (
    "OGC copyright notice (GML 3.1.1); W3C documents under their notices; OASIS xAL notice"
)
ARCHIVE_ROLE = (
    "Official CityGML 2.0 XSD modules, the xAL schema, and the OGC example city models "
    "under citygml/examples/2.0/"
)
GML_ROLE = (
    "GML 3.1.1 schema closure imported by CityGML, mirrored from schemas.opengis.net, "
    "w3.org, and docs.oasis-open.org"
)
CATALOG_SHA = "208099e84be26880b17346c607828045c93e6b0cd90127b1e9c253a9c7b7d700"
CATALOG_URI = "https://schemas.opengis.net/citygml/catalog.xml"

ARCHIVE_XSD_MEMBERS = {
    "citygml-2.0-citygmlbase-xsd": (
        "citygml/2.0/cityGMLBase.xsd",
        "f87fe8de043a835ca6dedef7d198ac53fbe0aa8d6496b4d230145c765f38f431",
    ),
    "citygml-2.0-appearance-xsd": (
        "citygml/appearance/2.0/appearance.xsd",
        "4199977b3c2775f7382cb49820a05d65270261fdbcf96ec40e196d1165d25eb3",
    ),
    "citygml-2.0-bridge-xsd": (
        "citygml/bridge/2.0/bridge.xsd",
        "9fd548e0e20d1c47973f04ef40721cac82160e766ed2ee36bc5a4f2c5a656cb6",
    ),
    "citygml-2.0-building-xsd": (
        "citygml/building/2.0/building.xsd",
        "906c8f7ed29ed6352b8d1372661a80de113794c938c4a0865ef2d7bdb38e7d15",
    ),
    "citygml-2.0-cityfurniture-xsd": (
        "citygml/cityfurniture/2.0/cityFurniture.xsd",
        "4acc55c502ede8d009b589a7f7a9a173d113730a903c36a744463e99e2ee253f",
    ),
    "citygml-2.0-cityobjectgroup-xsd": (
        "citygml/cityobjectgroup/2.0/cityObjectGroup.xsd",
        "abdbab7e0ce8b475c4b1f6e7086eecea8b6df6ca29daa0b0e90b3d55894e5936",
    ),
    "citygml-2.0-noise-ade-xsd": (
        "citygml/examples/2.0/ade/noise-ade/CityGML-NoiseADE.xsd",
        "0b29b57df6e6f527a5514e4b30d8c1f716a946966a2621544dba56758ca7e785",
    ),
    "citygml-2.0-robotics-stdop-xsd": (
        "citygml/examples/2.0/ade/robotics-ade/stdOp.xsd",
        "e1c37a90455807ccd3becc9f56be9db1934e5fc0c580d5eef33c17c5b4c0b41b",
    ),
    "citygml-2.0-robotics-unr-xsd": (
        "citygml/examples/2.0/ade/robotics-ade/unr.xsd",
        "7c4bb2e3b7c159194aa67fa0d61b85716a15ae4785c8a3c6cd14e192b4cc3665",
    ),
    "citygml-2.0-generics-xsd": (
        "citygml/generics/2.0/generics.xsd",
        "47b8bd89589ef221c3b97fe7a707cd867a14fa299010be8f27e99e0970c12d29",
    ),
    "citygml-2.0-landuse-xsd": (
        "citygml/landuse/2.0/landUse.xsd",
        "f98bdec0bc3ab81cc89e1574ffa7e0244042a4bae409ac9a971bed09c3247d8d",
    ),
    "citygml-2.0-profile-base-xsd": (
        "citygml/profiles/base/2.0/CityGML.xsd",
        "a511ec64ec364134fbcc2ebe0958c87289ac318490e6e539aa2b38fc4bcc6e68",
    ),
    "citygml-2.0-relief-xsd": (
        "citygml/relief/2.0/relief.xsd",
        "9cafca7d53f9d0fd9f2991fcb6d1abd527dcb6bd8394c01c977834c5ce2343fc",
    ),
    "citygml-2.0-texturedsurface-xsd": (
        "citygml/texturedsurface/2.0/texturedSurface.xsd",
        "af9b0e17621afd64758926432ec52715ac8369acc9e0ac353650892cb555bf0f",
    ),
    "citygml-2.0-transportation-xsd": (
        "citygml/transportation/2.0/transportation.xsd",
        "61623e4c11dc0dc914ba905cb797481d2bbd2e512ea35094a55b0f3527c52369",
    ),
    "citygml-2.0-tunnel-xsd": (
        "citygml/tunnel/2.0/tunnel.xsd",
        "e340351793ed8db7e980a89a632468ef41fa16ba2a57ea58535373d7db060dc9",
    ),
    "citygml-2.0-vegetation-xsd": (
        "citygml/vegetation/2.0/vegetation.xsd",
        "c9b3d43504399876d94d124c5f7af7f811c3259795ff69888a9d90aa619b2864",
    ),
    "citygml-2.0-waterbody-xsd": (
        "citygml/waterbody/2.0/waterBody.xsd",
        "150ffcbb3c822236741e9efb60612ce05f8d5db96b911ab2f808cbc493992b16",
    ),
    "citygml-2.0-xal-xsd": (
        "citygml/xAL/xAL.xsd",
        "c180d378496dd41551c64e0cd4a66ea323855f6de85018e05ab8114dbfa562f5",
    ),
}
SAMPLE_MEMBERS = {
    "citygml-2.0-building-lod0-gml": (
        "citygml/examples/2.0/building/Building_LOD0-EPSG25832.gml",
        "8d45fd65c0ddfc5ca881fffe659b3f757ee0608cea62eb73ccfa9addac6ba36f",
    ),
    "citygml-2.0-building-lod1-gml": (
        "citygml/examples/2.0/building/Building_LOD1-EPSG25832.gml",
        "bf4f91103557beab233fcc0dfc60646ced90e45f28108a508e8ce1116c084e40",
    ),
    "citygml-2.0-building-lod1-local-crs-gml": (
        "citygml/examples/2.0/building/Building_LOD1-LocalEngineeringCRS.gml",
        "7dd55005787996074333a90a6e6a49a66fb43332a988a93be8bfc9804c35813e",
    ),
    "citygml-2.0-building-lod2-gml": (
        "citygml/examples/2.0/building/Building_LOD2-EPSG25832.gml",
        "dab44af4b1b2bab21ac2607a7e7feb65fa99d23bdd6a7e3ca82e5d24257075d0",
    ),
    "citygml-2.0-building-lod3-gml": (
        "citygml/examples/2.0/building/Building_LOD3-EPSG25832.gml",
        "fe3b5532aca74c5d5b35554a74ba531f66efcfa7d96f9b6957ba7d0db5befc70",
    ),
    "citygml-2.0-building-lod4-gml": (
        "citygml/examples/2.0/building/Building_LOD4-EPSG25832.gml",
        "04886c93d4a194c78b164c877c8b8b7b0ce8b9dbf691f7a077d2861d78376171",
    ),
    "citygml-2.0-building-garage-lod2-gml": (
        "citygml/examples/2.0/building/Building_and_garage_LOD2-EPSG25832.gml",
        "2c7e9c228ecc2b6549c7dd655289b7239fdb15e1e95ad49db6a757742e271f0a",
    ),
}
GML_FILES = {
    "citygml-w3c-xlink-xsd": (
        "1999/xlink.xsd",
        "http://www.w3.org/1999/xlink.xsd",
        "https://www.w3.org/1999/xlink.xsd",
        "c3dbbaa28b884377ecd4a6c49d1f12566d8227cb0dce8ced10c0f66f8fa266e3",
    ),
    "citygml-w3c-xml-2001-xsd": (
        "2001/xml.xsd",
        "http://www.w3.org/2001/xml.xsd",
        "https://www.w3.org/2001/xml.xsd",
        "61960fb3131e38022caad5360e2f33a3382578ab3c80cd58bd74320ede61b20c",
    ),
    "citygml-w3c-xml-2009-01-xsd": (
        "2009/01/xml.xsd",
        "http://www.w3.org/2009/01/xml.xsd",
        "https://www.w3.org/2009/01/xml.xsd",
        "cc701736c42cc64126fad063bb95f94484b5de3b5f808a86ea098b0957aff829",
    ),
    "citygml-oasis-xal-xsd": (
        "election/external/xAL.xsd",
        "https://docs.oasis-open.org/election/external/xAL.xsd",
        "https://docs.oasis-open.org/election/external/xAL.xsd",
        "cc8353e803f2ccb594cea247b00935477d672f2c5b5affc95a04cb3721a50f0e",
    ),
    "citygml-gml-basictypes-xsd": (
        "gml/3.1.1/base/basicTypes.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/basicTypes.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/basicTypes.xsd",
        "1ad3ab76ce16b5d272d3b2adad25144eef5c340dcf4709f360ecbc092dc9111e",
    ),
    "citygml-gml-coordinateoperations-xsd": (
        "gml/3.1.1/base/coordinateOperations.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/coordinateOperations.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/coordinateOperations.xsd",
        "31e238a7625bb6f08d3b7f2d8cadd3817e0ccb269279ce0d4134d5848ad824b3",
    ),
    "citygml-gml-coordinatereferencesystems-xsd": (
        "gml/3.1.1/base/coordinateReferenceSystems.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/coordinateReferenceSystems.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/coordinateReferenceSystems.xsd",
        "5d194502380d66f6750c481f68ffbabefb4a8790dbebb4e3047135a871b29f83",
    ),
    "citygml-gml-coordinatesystems-xsd": (
        "gml/3.1.1/base/coordinateSystems.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/coordinateSystems.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/coordinateSystems.xsd",
        "ba5d4d351d1ecc275abaa88bc3f4e263526e869056ec8d11b6b4cfa6cf1eb5fd",
    ),
    "citygml-gml-coverage-xsd": (
        "gml/3.1.1/base/coverage.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/coverage.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/coverage.xsd",
        "68f46c8de0c0ccd9ccd02b0f490117edc2ca8d57c0609796173f2f4c658dabb3",
    ),
    "citygml-gml-dataquality-xsd": (
        "gml/3.1.1/base/dataQuality.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/dataQuality.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/dataQuality.xsd",
        "5e0398809ebf1885b04f413df12569a7eddc7773975db1ad3e57329b844a8151",
    ),
    "citygml-gml-datums-xsd": (
        "gml/3.1.1/base/datums.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/datums.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/datums.xsd",
        "68b341e83a6b7132e1ee63f8fcffadc5125a2bdbdda2e7d1a5611d8162ae4649",
    ),
    "citygml-gml-defaultstyle-xsd": (
        "gml/3.1.1/base/defaultStyle.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/defaultStyle.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/defaultStyle.xsd",
        "365b26485e119440901a25dd46886de12cfd2b0f27d8b465f1c506afa275d5a3",
    ),
    "citygml-gml-dictionary-xsd": (
        "gml/3.1.1/base/dictionary.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/dictionary.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/dictionary.xsd",
        "0c031a4cf085a1e495a85762172a13c5221c25af23007b3328f95ecc63601b79",
    ),
    "citygml-gml-direction-xsd": (
        "gml/3.1.1/base/direction.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/direction.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/direction.xsd",
        "6dcede87a2fec8d9daa1fcd605a5596481c528147990ca0856c33e60bee066f7",
    ),
    "citygml-gml-dynamicfeature-xsd": (
        "gml/3.1.1/base/dynamicFeature.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/dynamicFeature.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/dynamicFeature.xsd",
        "a17d6b052cb75ed6b342f9d7526b642daf31b715e588bc3b72cb0068a18b6afe",
    ),
    "citygml-gml-feature-xsd": (
        "gml/3.1.1/base/feature.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/feature.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/feature.xsd",
        "36dd578e74bfc913e7b8f78e1003a98bbabaadb693ea7d577dcb7ae8b5d86806",
    ),
    "citygml-gml-geometryaggregates-xsd": (
        "gml/3.1.1/base/geometryAggregates.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/geometryAggregates.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/geometryAggregates.xsd",
        "b438f20abb5697b87d68979c44021117a859bbb8f0bdf44488c68bfc8145ca2b",
    ),
    "citygml-gml-geometrybasic0d1d-xsd": (
        "gml/3.1.1/base/geometryBasic0d1d.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/geometryBasic0d1d.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/geometryBasic0d1d.xsd",
        "addfe8997866b9b19e06dcab4c36ec99a23cc352c9d66ca0c0dbac9b245d8421",
    ),
    "citygml-gml-geometrybasic2d-xsd": (
        "gml/3.1.1/base/geometryBasic2d.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/geometryBasic2d.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/geometryBasic2d.xsd",
        "f70d60629adf0e6cb17a735c0aa1367d4073458822c4a89e1034cfffebd050a9",
    ),
    "citygml-gml-geometrycomplexes-xsd": (
        "gml/3.1.1/base/geometryComplexes.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/geometryComplexes.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/geometryComplexes.xsd",
        "2ce094104fa5bde175fe1246e2c2612ae16862bd730b16896e04146954f7cb3d",
    ),
    "citygml-gml-geometryprimitives-xsd": (
        "gml/3.1.1/base/geometryPrimitives.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/geometryPrimitives.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/geometryPrimitives.xsd",
        "298d359d83610e0c0efd4ae14bdd3d38ab6167e08b065bfb72e66a209cac70fe",
    ),
    "citygml-gml-gml-xsd": (
        "gml/3.1.1/base/gml.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/gml.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/gml.xsd",
        "b7fcaf63660b8f9505c383edaf7ed4aa25d0750129eeb3819e1654dd996ff755",
    ),
    "citygml-gml-gmlbase-xsd": (
        "gml/3.1.1/base/gmlBase.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/gmlBase.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/gmlBase.xsd",
        "5853e7faf42272adeb8dea0c7739243fc5221228dd4ac2f16ea4eaf30ac67709",
    ),
    "citygml-gml-grids-xsd": (
        "gml/3.1.1/base/grids.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/grids.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/grids.xsd",
        "184a953eb4ee6bfe17c62e2a407446af602782d167916f1b7b2c0529f22114cd",
    ),
    "citygml-gml-measures-xsd": (
        "gml/3.1.1/base/measures.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/measures.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/measures.xsd",
        "c53bf83033bf989baa6ca50d956a46f90b23862ae2463879b9051d779ecdfaec",
    ),
    "citygml-gml-observation-xsd": (
        "gml/3.1.1/base/observation.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/observation.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/observation.xsd",
        "000a77173d4979e2cad9d696d173abad2d30c807e197f2cf05c45dc9e294187d",
    ),
    "citygml-gml-referencesystems-xsd": (
        "gml/3.1.1/base/referenceSystems.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/referenceSystems.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/referenceSystems.xsd",
        "d07424782a210b1719e3131a104a1f95dbd84ee789a9e8fed4f7d2a6c11c2b57",
    ),
    "citygml-gml-temporal-xsd": (
        "gml/3.1.1/base/temporal.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/temporal.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/temporal.xsd",
        "208f43442ebcf91666885396d2cac5dc06cb8da880a30bf26902d56fe2acbfe3",
    ),
    "citygml-gml-temporalreferencesystems-xsd": (
        "gml/3.1.1/base/temporalReferenceSystems.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/temporalReferenceSystems.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/temporalReferenceSystems.xsd",
        "a849439f6cf97b6f1ddc5ec6d0eace9d96d234cd6003277eab6787855b330e6e",
    ),
    "citygml-gml-temporaltopology-xsd": (
        "gml/3.1.1/base/temporalTopology.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/temporalTopology.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/temporalTopology.xsd",
        "c507feed9f9393e616c887189a6ad4dfb227e0cb51d9410a2f80dce395266925",
    ),
    "citygml-gml-topology-xsd": (
        "gml/3.1.1/base/topology.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/topology.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/topology.xsd",
        "08cbe50aa848765dfecda183106a91cc533e9615f46e0feebcc9d6d03d9ab23e",
    ),
    "citygml-gml-units-xsd": (
        "gml/3.1.1/base/units.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/units.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/units.xsd",
        "d7044a7aac4f4ed239dc5d6075cb9d8ce3cbf821472fb9bc3ac0007037052055",
    ),
    "citygml-gml-valueobjects-xsd": (
        "gml/3.1.1/base/valueObjects.xsd",
        "http://schemas.opengis.net/gml/3.1.1/base/valueObjects.xsd",
        "https://schemas.opengis.net/gml/3.1.1/base/valueObjects.xsd",
        "3e2eb6a488ec4ed70089b9ec8edc0d830305dd5efc8c754b6dec57566332679d",
    ),
    "citygml-gml-smil20-language-xsd": (
        "gml/3.1.1/smil/smil20-language.xsd",
        "http://schemas.opengis.net/gml/3.1.1/smil/smil20-language.xsd",
        "https://schemas.opengis.net/gml/3.1.1/smil/smil20-language.xsd",
        "71a6af850b0701b34c594ba749ed42ce621cf669b3cb0ec339ce9dd254314787",
    ),
    "citygml-gml-smil20-xsd": (
        "gml/3.1.1/smil/smil20.xsd",
        "http://schemas.opengis.net/gml/3.1.1/smil/smil20.xsd",
        "https://schemas.opengis.net/gml/3.1.1/smil/smil20.xsd",
        "3e5224ef365247c202680e64d8e7bba4882697bc38442bbb883a8dd12cb86315",
    ),
}
OASIS_MAPPINGS = {
    "http://docs.oasis-open.org/election/external/xAL.xsd": (
        "citygml-oasis-xal-xsd",
        GML_REVISION,
    ),
    "http://schemas.opengis.net/citygml/2.0/cityGMLBase.xsd": (
        "citygml-2.0-citygmlbase-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/appearance/2.0/appearance.xsd": (
        "citygml-2.0-appearance-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/bridge/2.0/bridge.xsd": (
        "citygml-2.0-bridge-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/building/2.0/building.xsd": (
        "citygml-2.0-building-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/cityfurniture/2.0/cityFurniture.xsd": (
        "citygml-2.0-cityfurniture-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/cityobjectgroup/2.0/cityObjectGroup.xsd": (
        "citygml-2.0-cityobjectgroup-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/generics/2.0/generics.xsd": (
        "citygml-2.0-generics-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/landuse/2.0/landUse.xsd": (
        "citygml-2.0-landuse-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/relief/2.0/relief.xsd": (
        "citygml-2.0-relief-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/texturedsurface/2.0/texturedSurface.xsd": (
        "citygml-2.0-texturedsurface-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/transportation/2.0/transportation.xsd": (
        "citygml-2.0-transportation-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/tunnel/2.0/tunnel.xsd": (
        "citygml-2.0-tunnel-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/vegetation/2.0/vegetation.xsd": (
        "citygml-2.0-vegetation-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/citygml/waterbody/2.0/waterBody.xsd": (
        "citygml-2.0-waterbody-xsd",
        ARCHIVE_REVISION,
    ),
    "http://schemas.opengis.net/gml/3.1.1/base/gml.xsd": (
        "citygml-gml-gml-xsd",
        GML_REVISION,
    ),
    "http://schemas.opengis.net/gml/3.1.1/smil/smil20.xsd": (
        "citygml-gml-smil20-xsd",
        GML_REVISION,
    ),
    "http://www.w3.org/1999/xlink.xsd": ("citygml-w3c-xlink-xsd", GML_REVISION),
    "http://www.w3.org/2001/xml.xsd": ("citygml-w3c-xml-2001-xsd", GML_REVISION),
    "http://www.w3.org/2009/01/xml.xsd": ("citygml-w3c-xml-2009-01-xsd", GML_REVISION),
}


ARCHIVE = "2012-03-09"
COMMON = "2026-11-03"
ARCHIVE_NAMES = (
    "citygml-2.0-building-xsd",
    "citygml-2.0-citygmlbase-xsd",
    "citygml-2.0-appearance-xsd",
    "citygml-2.0-bridge-xsd",
    "citygml-2.0-cityfurniture-xsd",
    "citygml-2.0-cityobjectgroup-xsd",
    "citygml-2.0-noise-ade-xsd",
    "citygml-2.0-robotics-stdop-xsd",
    "citygml-2.0-robotics-unr-xsd",
    "citygml-2.0-generics-xsd",
    "citygml-2.0-landuse-xsd",
    "citygml-2.0-profile-base-xsd",
    "citygml-2.0-relief-xsd",
    "citygml-2.0-texturedsurface-xsd",
    "citygml-2.0-transportation-xsd",
    "citygml-2.0-tunnel-xsd",
    "citygml-2.0-vegetation-xsd",
    "citygml-2.0-waterbody-xsd",
    "citygml-2.0-xal-xsd",
)
COMMON_NAMES = (
    "citygml-w3c-xlink-xsd",
    "citygml-w3c-xml-2001-xsd",
    "citygml-w3c-xml-2009-01-xsd",
    "citygml-oasis-xal-xsd",
    "citygml-gml-basictypes-xsd",
    "citygml-gml-coordinateoperations-xsd",
    "citygml-gml-coordinatereferencesystems-xsd",
    "citygml-gml-coordinatesystems-xsd",
    "citygml-gml-coverage-xsd",
    "citygml-gml-dataquality-xsd",
    "citygml-gml-datums-xsd",
    "citygml-gml-defaultstyle-xsd",
    "citygml-gml-dictionary-xsd",
    "citygml-gml-direction-xsd",
    "citygml-gml-dynamicfeature-xsd",
    "citygml-gml-feature-xsd",
    "citygml-gml-geometryaggregates-xsd",
    "citygml-gml-geometrybasic0d1d-xsd",
    "citygml-gml-geometrybasic2d-xsd",
    "citygml-gml-geometrycomplexes-xsd",
    "citygml-gml-geometryprimitives-xsd",
    "citygml-gml-gml-xsd",
    "citygml-gml-gmlbase-xsd",
    "citygml-gml-grids-xsd",
    "citygml-gml-measures-xsd",
    "citygml-gml-observation-xsd",
    "citygml-gml-referencesystems-xsd",
    "citygml-gml-temporal-xsd",
    "citygml-gml-temporalreferencesystems-xsd",
    "citygml-gml-temporaltopology-xsd",
    "citygml-gml-topology-xsd",
    "citygml-gml-units-xsd",
    "citygml-gml-valueobjects-xsd",
    "citygml-gml-smil20-language-xsd",
    "citygml-gml-smil20-xsd",
)
RESOURCE_IDS = (
    *(f"catalog:pyxsd-catalog/resource/{name}@{ARCHIVE}" for name in ARCHIVE_NAMES),
    *(f"catalog:pyxsd-catalog/resource/{name}@{COMMON}" for name in COMMON_NAMES),
    "catalog:pyxsd-catalog/resource/citygml-oasis-catalog@1",
)
DIGESTS = (
    "906c8f7ed29ed6352b8d1372661a80de113794c938c4a0865ef2d7bdb38e7d15",
    "f87fe8de043a835ca6dedef7d198ac53fbe0aa8d6496b4d230145c765f38f431",
    "4199977b3c2775f7382cb49820a05d65270261fdbcf96ec40e196d1165d25eb3",
    "9fd548e0e20d1c47973f04ef40721cac82160e766ed2ee36bc5a4f2c5a656cb6",
    "4acc55c502ede8d009b589a7f7a9a173d113730a903c36a744463e99e2ee253f",
    "abdbab7e0ce8b475c4b1f6e7086eecea8b6df6ca29daa0b0e90b3d55894e5936",
    "0b29b57df6e6f527a5514e4b30d8c1f716a946966a2621544dba56758ca7e785",
    "e1c37a90455807ccd3becc9f56be9db1934e5fc0c580d5eef33c17c5b4c0b41b",
    "7c4bb2e3b7c159194aa67fa0d61b85716a15ae4785c8a3c6cd14e192b4cc3665",
    "47b8bd89589ef221c3b97fe7a707cd867a14fa299010be8f27e99e0970c12d29",
    "f98bdec0bc3ab81cc89e1574ffa7e0244042a4bae409ac9a971bed09c3247d8d",
    "a511ec64ec364134fbcc2ebe0958c87289ac318490e6e539aa2b38fc4bcc6e68",
    "9cafca7d53f9d0fd9f2991fcb6d1abd527dcb6bd8394c01c977834c5ce2343fc",
    "af9b0e17621afd64758926432ec52715ac8369acc9e0ac353650892cb555bf0f",
    "61623e4c11dc0dc914ba905cb797481d2bbd2e512ea35094a55b0f3527c52369",
    "e340351793ed8db7e980a89a632468ef41fa16ba2a57ea58535373d7db060dc9",
    "c9b3d43504399876d94d124c5f7af7f811c3259795ff69888a9d90aa619b2864",
    "150ffcbb3c822236741e9efb60612ce05f8d5db96b911ab2f808cbc493992b16",
    "c180d378496dd41551c64e0cd4a66ea323855f6de85018e05ab8114dbfa562f5",
    "c3dbbaa28b884377ecd4a6c49d1f12566d8227cb0dce8ced10c0f66f8fa266e3",
    "61960fb3131e38022caad5360e2f33a3382578ab3c80cd58bd74320ede61b20c",
    "cc701736c42cc64126fad063bb95f94484b5de3b5f808a86ea098b0957aff829",
    "cc8353e803f2ccb594cea247b00935477d672f2c5b5affc95a04cb3721a50f0e",
    "1ad3ab76ce16b5d272d3b2adad25144eef5c340dcf4709f360ecbc092dc9111e",
    "31e238a7625bb6f08d3b7f2d8cadd3817e0ccb269279ce0d4134d5848ad824b3",
    "5d194502380d66f6750c481f68ffbabefb4a8790dbebb4e3047135a871b29f83",
    "ba5d4d351d1ecc275abaa88bc3f4e263526e869056ec8d11b6b4cfa6cf1eb5fd",
    "68f46c8de0c0ccd9ccd02b0f490117edc2ca8d57c0609796173f2f4c658dabb3",
    "5e0398809ebf1885b04f413df12569a7eddc7773975db1ad3e57329b844a8151",
    "68b341e83a6b7132e1ee63f8fcffadc5125a2bdbdda2e7d1a5611d8162ae4649",
    "365b26485e119440901a25dd46886de12cfd2b0f27d8b465f1c506afa275d5a3",
    "0c031a4cf085a1e495a85762172a13c5221c25af23007b3328f95ecc63601b79",
    "6dcede87a2fec8d9daa1fcd605a5596481c528147990ca0856c33e60bee066f7",
    "a17d6b052cb75ed6b342f9d7526b642daf31b715e588bc3b72cb0068a18b6afe",
    "36dd578e74bfc913e7b8f78e1003a98bbabaadb693ea7d577dcb7ae8b5d86806",
    "b438f20abb5697b87d68979c44021117a859bbb8f0bdf44488c68bfc8145ca2b",
    "addfe8997866b9b19e06dcab4c36ec99a23cc352c9d66ca0c0dbac9b245d8421",
    "f70d60629adf0e6cb17a735c0aa1367d4073458822c4a89e1034cfffebd050a9",
    "2ce094104fa5bde175fe1246e2c2612ae16862bd730b16896e04146954f7cb3d",
    "298d359d83610e0c0efd4ae14bdd3d38ab6167e08b065bfb72e66a209cac70fe",
    "b7fcaf63660b8f9505c383edaf7ed4aa25d0750129eeb3819e1654dd996ff755",
    "5853e7faf42272adeb8dea0c7739243fc5221228dd4ac2f16ea4eaf30ac67709",
    "184a953eb4ee6bfe17c62e2a407446af602782d167916f1b7b2c0529f22114cd",
    "c53bf83033bf989baa6ca50d956a46f90b23862ae2463879b9051d779ecdfaec",
    "000a77173d4979e2cad9d696d173abad2d30c807e197f2cf05c45dc9e294187d",
    "d07424782a210b1719e3131a104a1f95dbd84ee789a9e8fed4f7d2a6c11c2b57",
    "208f43442ebcf91666885396d2cac5dc06cb8da880a30bf26902d56fe2acbfe3",
    "a849439f6cf97b6f1ddc5ec6d0eace9d96d234cd6003277eab6787855b330e6e",
    "c507feed9f9393e616c887189a6ad4dfb227e0cb51d9410a2f80dce395266925",
    "08cbe50aa848765dfecda183106a91cc533e9615f46e0feebcc9d6d03d9ab23e",
    "d7044a7aac4f4ed239dc5d6075cb9d8ce3cbf821472fb9bc3ac0007037052055",
    "3e2eb6a488ec4ed70089b9ec8edc0d830305dd5efc8c754b6dec57566332679d",
    "71a6af850b0701b34c594ba749ed42ce621cf669b3cb0ec339ce9dd254314787",
    "3e5224ef365247c202680e64d8e7bba4882697bc38442bbb883a8dd12cb86315",
    "208099e84be26880b17346c607828045c93e6b0cd90127b1e9c253a9c7b7d700",
)
CORE = "http://www.opengis.net/citygml/2.0"
BLDG = "http://www.opengis.net/citygml/building/2.0"
GML = "http://www.opengis.net/gml"
SAMPLE = """\
<?xml version="1.0" encoding="UTF-8"?>
<core:CityModel xmlns:core="http://www.opengis.net/citygml/2.0"
                xmlns:bldg="http://www.opengis.net/citygml/building/2.0"
                xmlns:gml="http://www.opengis.net/gml">
  <gml:name>Example</gml:name>
  <core:cityObjectMember>
    <bldg:Building gml:id="b1">
      <gml:name>House</gml:name>
      <bldg:function>1000</bldg:function>
    </bldg:Building>
  </core:cityObjectMember>
</core:CityModel>
"""
INVALID = SAMPLE.replace("</bldg:Building>", "<bldg:unknownElement/></bldg:Building>")


def cid(kind: str, name: str, revision: str = "1") -> str:
    return f"catalog:{NAMESPACE}/{kind}/{name}@{revision}"


def get(catalog, identity):
    return catalog.get(identity)


@pytest.fixture(scope="module")
def catalog():
    return Catalog.discover()


def test_citygml_manifest_publishes_archive_members_and_https_locators(catalog):
    assert "installed:pyxsd-catalog:pyxsd-catalog:citygml/schema" in catalog.sources
    for name, (entry, entry_sha) in {**ARCHIVE_XSD_MEMBERS, **SAMPLE_MEMBERS}.items():
        record = get(catalog, cid("resource", name, ARCHIVE_REVISION))
        assert isinstance(record, ResourceRecord)
        assert record.revision == ARCHIVE_REVISION
        assert entry in record.description
        assert ARCHIVE_REVISION_TEXT in record.description
        assert record.url == ARCHIVE_URL
        assert record.path is None
        assert record.sha256 == ARCHIVE_SHA
        assert record.archive_entry == entry
        assert record.entry_sha256 == entry_sha
        assert record.media_type == "application/zip"
        assert record.license == OGC_LICENSE
        assert record.role == ARCHIVE_ROLE
        assert record.byte_size is None
    for name, (path, legacy_url, locator_url, digest) in GML_FILES.items():
        record = get(catalog, cid("resource", name, GML_REVISION))
        assert isinstance(record, ResourceRecord)
        assert record.revision == GML_REVISION
        assert path in record.description
        assert legacy_url in record.description
        assert locator_url in record.description
        assert GML_REVISION_TEXT in record.description
        assert record.url == locator_url
        assert record.url is not None and record.url.startswith("https://")
        assert record.path is None
        assert record.sha256 == digest
        assert record.archive_entry is None
        assert record.entry_sha256 is None
        assert record.media_type == "application/xml"
        assert record.license == GML_LICENSE
        assert record.role == GML_ROLE
        assert record.byte_size is None
        if legacy_url.startswith("http://"):
            assert record.url == "https://" + legacy_url.removeprefix("http://")
        else:
            assert record.url == legacy_url

    mapped = get(catalog, cid("resource", "citygml-oasis-catalog"))
    assert isinstance(mapped, ResourceRecord)
    assert mapped.revision == "1"
    assert mapped.url is None
    assert mapped.path == "citygml/assets/catalog.xml"
    assert mapped.sha256 == CATALOG_SHA
    assert mapped.media_type == "application/xml"
    assert mapped.license == "Apache-2.0"
    assert mapped.role == "OASIS XML catalog"
    data = importlib.resources.files("pyxsd_catalog").joinpath(mapped.path).read_bytes()
    assert len(data) == mapped.byte_size
    assert sha256(data).hexdigest() == CATALOG_SHA

    assert (MANIFESTS / "schema.toml").is_file()
    manifest = ManifestReader.read(
        (MANIFESTS / "schema.toml").read_bytes(),
        source_id="package:pyxsd_catalog:citygml/manifests/schema.toml",
    )
    assert manifest.manifest_id == "citygml/schema"
    assert manifest.namespace == NAMESPACE
    assert manifest.manifest_revision == "2027-01-01"
    assert manifest.extension_data == {}
    assert manifest.aliases == {}


def test_citygml_oasis_catalog_maps_every_schema_url_both_ways(catalog, tmp_path):
    record = get(catalog, cid("resource", "citygml-oasis-catalog"))
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    view = store.read_local(record, provenance=record.provenance)
    data = view.read_bytes()
    assert sha256(data).hexdigest() == CATALOG_SHA
    parsed = XmlCatalog.parse(data, uri=CATALOG_URI)
    resolver = XmlCatalogResolver(parsed)
    for base_url, (name, revision) in OASIS_MAPPINGS.items():
        target = cid("resource", name, revision)
        for url in (base_url, base_url.replace("http://", "https://", 1)):
            assert resolver.resolve_uri(url) == target
            assert resolver.resolve_system(url) == target
    assert resolver.resolve_uri("http://example.invalid/other.xsd") is None
    assert resolver.resolve_system("http://example.invalid/other.xsd") is None


def test_citygml_schema_and_format_records_preserve_contracts(catalog):
    schema = get(catalog, cid("schema", "citygml-2.0"))
    assert isinstance(schema, SchemaRecord)
    assert schema.language == "xsd"
    assert str(schema.resource.to_id()) == cid(
        "resource", "citygml-2.0-building-xsd", ARCHIVE_REVISION
    )
    assert schema.namespaces == (
        "http://www.opengis.net/citygml/2.0",
        "http://www.opengis.net/citygml/building/2.0",
    )
    assert [str(item.to_id()) for item in schema.suggested_for] == [cid("format", "citygml")]

    citygml = get(catalog, cid("format", "citygml"))
    assert isinstance(citygml, FormatRecord)
    assert citygml.representation == "xdm-document"
    assert citygml.media_type == "application/xml"
    assert citygml.extensions == ("gml",)
    assert citygml.root_namespaces == ("http://www.opengis.net/citygml/2.0",)
    assert citygml.root_local_names == ("CityModel",)
    assert [str(item.to_id()) for item in citygml.suggested_schemas] == [
        cid("schema", "citygml-2.0")
    ]


SCHEMA_ID = cid("schema", "citygml-2.0")
OASIS_RESOURCE_ID = cid("resource", "citygml-oasis-catalog")
SCHEMA_ENTRY_ID = cid("resource", "citygml-2.0-building-xsd", ARCHIVE_REVISION)


def _install_empty_transport(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    fake = SimpleNamespace(requests=[])

    def deny_fetch(self, url: str, *, limits: object) -> object:
        fake.requests.append(url)
        raise AssertionError(f"network fetch attempted: {url}")

    def deny_resolution(*args: object, **kwargs: object) -> object:
        raise AssertionError("network address resolution attempted")

    monkeypatch.setattr(HttpClientTransport, "fetch", deny_fetch)
    monkeypatch.setattr(socket, "getaddrinfo", deny_resolution)
    return fake


def _deny_temporary_materialization(monkeypatch: pytest.MonkeyPatch) -> None:
    def deny_materialize(self: object) -> object:
        raise AssertionError("archive materialization attempted")

    def deny_tempdir(*args: object, **kwargs: object) -> object:
        raise AssertionError("temporary directory materialization attempted")

    monkeypatch.setattr(ResolvedArchive, "materialize", deny_materialize)
    monkeypatch.setattr(tempfile, "TemporaryDirectory", deny_tempdir)


def _assert_schema_parses(schema):
    assert schema.mode == ParseModes.NAMESPACED
    assert all(issue.phase == "schema" for issue in schema.report.issues)
    document = schema.parse(StringIO(SAMPLE))
    assert type(document.root).__name__ == "CityModelType"
    assert not [issue for issue in document.report.issues if issue.phase != "schema"]
    building = document.to_dict(typed=False)[f"{{{CORE}}}cityObjectMember"][f"{{{BLDG}}}Building"]
    assert building[f"@{{{GML}}}id"] == "b1"
    assert building[f"{{{BLDG}}}function"] == "1000"
    bad = schema.parse(StringIO(INVALID))
    instance = [issue for issue in bad.report.issues if issue.phase != "schema"]
    assert [issue.code for issue in instance] == ["unexpected-element"]
    return document


def _offline_policy(cache) -> CatalogResourcePolicy:
    return CatalogResourcePolicy(
        Catalog.discover(),
        RemoteResourcePolicy(
            allowed_origins=ORIGINS,
            limits=RemoteLimits(response_bytes=SOURCE_BYTES),
        ),
        store=VerifiedResourceStore(
            ResourceCache(cache),
            ResourceLimits(source_bytes=SOURCE_BYTES),
        ),
        fetch_mode=FetchMode.OFFLINE,
    )


def test_tests_run_against_the_installed_catalog_distribution():
    package = Path(pyxsd_catalog.__file__).resolve()
    assert package.is_relative_to(Path(sys.prefix).resolve())


def test_installed_catalog_discovers_citygml_through_recursive_source():
    catalog = Catalog.discover()
    assert "installed:pyxsd-catalog:pyxsd-catalog:citygml/schema" in catalog.sources
    schema = catalog.get(SCHEMA_ID)
    assert isinstance(schema, SchemaRecord)
    assert schema.namespace == NAMESPACE
    assert schema.provenance is not None
    assert schema.provenance.manifest_id == "citygml/schema"
    assert schema.provenance.manifest_path == "citygml/manifests/schema.toml"
    assert schema.provenance.manifest_revision == "2027-01-01"
    assert schema.provenance.source_id == "installed:pyxsd-catalog:pyxsd-catalog:citygml/schema"
    assert schema.language == "xsd"
    assert str(schema.resource.to_id()) == SCHEMA_ENTRY_ID
    assert schema.namespaces == (
        "http://www.opengis.net/citygml/2.0",
        "http://www.opengis.net/citygml/building/2.0",
    )
    assert [str(item.to_id()) for item in schema.suggested_for] == [cid("format", "citygml")]
    assert [str(item.to_id()) for item in schema.closure] == list(RESOURCE_IDS)
    assert schema.binding is not None
    assert schema.binding.preset == "namespaced"
    assert dict(schema.binding.overrides) == {}
    assert schema.acquisition is not None
    assert schema.acquisition.origins == ORIGINS
    assert schema.acquisition.max_response_bytes == SOURCE_BYTES
    assert schema.resolver is not None
    assert schema.resolver.kind == "oasis-xml-catalog"
    assert str(schema.resolver.resource.to_id()) == OASIS_RESOURCE_ID
    assert schema.resolver.base_uri == CATALOG_URI
    assert schema.extensions is None

    format_record = catalog.get(cid("format", "citygml"))
    assert isinstance(format_record, FormatRecord)
    assert format_record.representation == "xdm-document"
    assert format_record.media_type == "application/xml"
    assert format_record.extensions == ("gml",)
    assert format_record.root_namespaces == ("http://www.opengis.net/citygml/2.0",)
    assert format_record.root_local_names == ("CityModel",)
    assert [str(item.to_id()) for item in format_record.suggested_schemas] == [SCHEMA_ID]


def test_citygml_schema_wrapper_and_flat_manifest_are_absent():
    citygml_root = Path(pyxsd_catalog.__file__).resolve().parent / "citygml"
    assert not (citygml_root / "schemas.py").exists()
    assert (
        importlib.resources.files("pyxsd_catalog")
        .joinpath("citygml", "manifests", "schema.toml")
        .is_file()
    )
    manifests_root = Path(pyxsd_catalog.__file__).resolve().parent / "manifests"
    assert not (manifests_root / "citygml.toml").exists()
    assert "variant" not in inspect.signature(Catalog.schema_source).parameters
    for method in (SchemaSource.fetch, SchemaSource.compile):
        assert "variant" not in inspect.signature(method).parameters


def test_packaged_resolver_is_verified_without_checkout():
    catalog = Catalog.discover()
    record = catalog.get(cid("resource", "citygml-oasis-catalog"))
    assert record.url is None
    assert record.path == "citygml/assets/catalog.xml"
    schema = catalog.get(SCHEMA_ID)
    assert schema.resolver.base_uri == CATALOG_URI


def test_tampered_mapping_never_uses_cached_remote_copy(tmp_path, monkeypatch):
    catalog = Catalog.discover()
    record = catalog.get(OASIS_RESOURCE_ID)
    original = importlib.resources.files("pyxsd_catalog").joinpath(record.path).read_bytes()
    store = VerifiedResourceStore(ResourceCache(tmp_path / "cache"))
    old_url = "https://example.invalid/catalog.xml"
    old_record = replace(record, path=None, url=old_url)
    store.put(old_record, ResourceData(old_url, original), provenance=record.provenance)

    shadow = tmp_path / "shadow_citygml"
    member = shadow / record.path
    member.parent.mkdir(parents=True)
    (shadow / "__init__.py").write_text("", encoding="utf-8")
    member.write_bytes(original + b"tampered")
    monkeypatch.syspath_prepend(str(tmp_path))
    provenance = replace(record.provenance, package=PackageLocator("shadow_citygml"))
    with pytest.raises(ResourceVerificationError):
        store.read_local(record, provenance=provenance).read_bytes()


def test_schema_source_declares_closure_binding_acquisition_and_resolver(tmp_path):
    catalog = Catalog.discover()
    cache = tmp_path / "cache"
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    assert isinstance(source, SchemaSource)
    assert str(source.record.id) == SCHEMA_ID
    assert source.schema is source.record
    assert [str(item.id) for item in source.closure] == list(RESOURCE_IDS)
    assert source.binding.preset == "namespaced"
    assert dict(source.binding.overrides) == {}
    assert source.acquisition is not None
    assert source.acquisition.origins == ORIGINS
    assert source.acquisition.max_response_bytes == SOURCE_BYTES
    assert source.resolver is not None
    assert source.resolver.kind == "oasis-xml-catalog"
    assert str(source.resolver.resource.to_id()) == OASIS_RESOURCE_ID
    assert source.resolver.base_uri == CATALOG_URI
    assert source.extensions is None
    assert not cache.exists()


def test_fetch_schema_then_compile_offline_with_oasis_mappings(tmp_path, monkeypatch):
    cache = tmp_path / "cache"
    catalog = Catalog.discover()
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    fetched = source.fetch()
    assert [str(item.record_id) for item in fetched] == list(RESOURCE_IDS)
    assert [item.digest for item in fetched] == list(DIGESTS)
    assert fetched[0].archive_entry == "citygml/building/2.0/building.xsd"
    assert fetched[-1].archive_entry is None

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    schema = source.compile()
    _assert_schema_parses(schema)
    assert fake.requests == []

    assert source.compile() is schema
    assert catalog.schema_source(SCHEMA_ID, cache_root=str(cache)).compile() is schema
    fresh = source.compile(fresh=True)
    assert fresh is not schema
    _assert_schema_parses(fresh)
    assert fake.requests == []

    assert [str(item.record_id) for item in source.fetch()] == list(RESOURCE_IDS)
    assert fake.requests == []

    with pytest.raises(ResourceUnavailable) as caught:
        Schema.compile(
            SCHEMA_ENTRY_ID,
            mode=MODE,
            resource_policy=_offline_policy(cache),
        )
    assert "http://schemas.opengis.net/gml/3.1.1/base/gml.xsd" in (caught.value.remediation.summary)
    assert fake.requests == []


def test_compile_schema_allows_network_from_empty_cache(tmp_path, monkeypatch):
    cache = tmp_path / "ondemand"
    catalog = Catalog.discover()
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    schema = source.compile(allow_network=True)
    _assert_schema_parses(schema)
    assert source.compile(allow_network=True) is schema

    fake = _install_empty_transport(monkeypatch)
    _deny_temporary_materialization(monkeypatch)

    offline = source.compile(fresh=True)
    assert offline is not schema
    _assert_schema_parses(offline)
    assert fake.requests == []

    assert [str(item.record_id) for item in source.fetch()] == list(RESOURCE_IDS)
    assert fake.requests == []


def test_compile_schema_without_network_never_fetches_missing_resources(tmp_path, monkeypatch):
    fake = _install_empty_transport(monkeypatch)
    catalog = Catalog.discover()
    cache = tmp_path / "empty"
    source = catalog.schema_source(SCHEMA_ID, cache_root=cache)
    with pytest.raises(ResourceUnavailable) as caught:
        source.compile()
    assert fake.requests == []
    assert caught.value.remediation is not None
    assert not cache.exists()


def test_citygml_resolver_mismatch_fails_at_catalog_load(tmp_path):
    manifest = (MANIFESTS / "schema.toml").read_text(encoding="utf-8")
    mismatched = manifest.replace(
        'resource = "resource/citygml-oasis-catalog@1"',
        'resource = "resource/citygml-oasis-catalog@missing"',
    )
    path = tmp_path / "mismatch.toml"
    path.write_text(mismatched, encoding="utf-8")
    from pyxsd.catalog import CatalogDefinitionError, FileCatalogSource

    with pytest.raises(CatalogDefinitionError, match="resolver"):
        Catalog.load([FileCatalogSource(path)])
