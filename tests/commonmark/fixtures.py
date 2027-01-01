NS = "urn:pyxsd-catalog:commonmark:1"


def document(body="", *, preset="gfm-like", namespace=NS):
    return f'<document xmlns="{namespace}" preset="{preset}">{body}</document>'.encode()


VALID = [
    document(),
    document(
        '<heading level="6" map-start="0" map-end="0"/>'
        '<ordered-list start="0"><list-item><paragraph hidden="true"><text>zero</text>'
        "</paragraph></list-item></ordered-list>"
        "<blockquote/><bullet-list><list-item/></bullet-list><thematic-break/>"
        '<code-block>  code\n</code-block><fence markup="```" info="python">x\n</fence>'
        "<html-block>&lt;div&gt;</html-block>"
        "<paragraph><emphasis><strong><strikethrough><text>text</text></strikethrough>"
        '</strong></emphasis><code-inline>x</code-inline><link href="" title="tip"/>'
        '<image src="x"/><hardbreak/><softbreak/><html-inline>&lt;b&gt;</html-inline></paragraph>'
        '<table><table-head><table-row><table-heading align="left"/></table-row></table-head>'
        '<table-body><table-row><table-data align="right"/></table-row></table-body></table>'
    ),
]

INVALID = [
    document().replace(b"document", b"other"),
    document(namespace="urn:other"),
    document(preset="commonmark"),
    document('<heading level="7"/>'),
    document('<ordered-list start="-1"><list-item/></ordered-list>'),
    document('<paragraph map-start="-1" map-end="0"/>'),
    document('<paragraph map-start="x" map-end="0"/>'),
    document('<paragraph map-start="0"/>'),
    document('<paragraph hidden="no"/>'),
    document("<paragraph>mixed<text>content</text></paragraph>"),
    document(
        '<table><table-head><table-row><table-heading align="justify"/></table-row>'
        "</table-head></table>"
    ),
    document("<table><table-row><table-heading/></table-row></table>"),
    document("<table><table-head><table-row><table-data/></table-row></table-head></table>"),
    document('<fence markup="```" info=""/>'),
]
