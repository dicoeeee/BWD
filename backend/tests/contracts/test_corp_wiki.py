import hashlib

import pytest

from bwd.kernel.errors import NotFoundError


def test_space_url_revision_and_fallback_scope(ports):
    api = ports.corp_wiki
    (meta,) = api.list_pages(["alpha"])
    assert api.list_pages([meta.url, "alpha"]) == [meta]
    content = api.get_page(meta.page_id)
    assert content.revision == "r1" and content.title == meta.title
    assert content.content_sha256 == hashlib.sha256(content.raw_content.encode()).hexdigest()
    assert api.search_fallback("java", "alpha", 1)[0].page_id == meta.page_id
    assert api.search_fallback("java", "beta") == []
    assert api.search_fallback("java", "alpha", 0) == []
    with pytest.raises(NotFoundError):
        api.get_page("missing")


def test_revision_can_be_absent(ports, publish_wiki):
    api = ports.corp_wiki
    publish_wiki("alpha", "wiki-alpha", None, "# changed", "https://wiki.invalid/a")
    assert api.get_page("wiki-alpha").revision is None
    assert api.list_pages(["alpha"])[0].title == "changed"
