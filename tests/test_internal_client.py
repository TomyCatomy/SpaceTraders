import json

import httpx
import pytest
from pydantic import BaseModel

from client.httpx_wrapping.internal_client import InternalClient


class Item(BaseModel):
    id: int


def make_client(handler) -> InternalClient:
    http = httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(handler))
    return InternalClient(http)


async def test_get_unwraps_data_envelope():
    client = make_client(lambda request: httpx.Response(200, json={"data": {"id": 7}}))
    assert await client.get(Item, "/item") == Item(id=7)


async def test_get_raises_on_http_error():
    client = make_client(lambda request: httpx.Response(401, json={"error": {}}))
    with pytest.raises(httpx.HTTPStatusError):
        await client.get(Item, "/item")


async def test_set_auth_token_sends_bearer_header():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers.get("Authorization")
        return httpx.Response(200, json={"data": {"id": 1}})

    client = make_client(handler)
    client.set_auth_token("abc")
    await client.get(Item, "/item")
    assert seen["auth"] == "Bearer abc"


def paged_handler(total: int, limit: int, requested_pages: list):
    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params.get("page", "1"))
        requested_pages.append(page)
        start = (page - 1) * limit
        items = [{"id": i} for i in range(start, min(start + limit, total))]
        return httpx.Response(200, json={"data": items, "meta": {"total": total, "page": page, "limit": limit}})

    return handler


async def test_paginated_list_fetches_all_pages():
    pages = []
    client = make_client(paged_handler(total=5, limit=2, requested_pages=pages))
    items = await client.get_paginated_list(Item, "/items")
    assert [i.id for i in items] == [0, 1, 2, 3, 4]
    assert pages == [1, 2, 3]


async def test_paginated_list_respects_max_count():
    pages = []
    client = make_client(paged_handler(total=10, limit=2, requested_pages=pages))
    items = await client.get_paginated_list(Item, "/items", max_count=3)
    assert [i.id for i in items] == [0, 1, 2]
    assert pages == [1, 2]


async def test_paginated_list_stops_when_the_list_shrinks_while_paging():
    pages = []
    shrunk = paged_handler(total=3, limit=2, requested_pages=pages)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.params.get("page", "1") == "1":  # page 1 still says 6 items; the rest vanished meanwhile
            pages.append(1)
            return httpx.Response(200, json={"data": [{"id": 0}, {"id": 1}], "meta": {"total": 6, "page": 1,
                                                                                     "limit": 2}})
        return shrunk(request)

    client = make_client(handler)
    items = await client.get_paginated_list(Item, "/items")
    assert [i.id for i in items] == [0, 1, 2]
    assert pages == [1, 2, 3]


async def test_post_sends_json_object_not_double_encoded_string():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"data": {"id": 1}})

    client = make_client(handler)
    await client.post(Item, "/item", Item(id=3))
    assert seen["body"] == {"id": 3}


async def test_post_omits_none_fields():
    seen = {}

    class Req(BaseModel):
        a: int
        b: int | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"data": {"id": 1}})

    await make_client(handler).post(Item, "/item", Req(a=1))
    assert seen["body"] == {"a": 1}
