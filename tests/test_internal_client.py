import json

import httpx
import pytest
from pydantic import BaseModel

from client.errors import ApiError
from client.httpx_wrapping.internal_client import PAGE_LIMIT, InternalClient


class Item(BaseModel):
    id: int


def make_client(handler, max_retries: int = 3) -> InternalClient:
    http = httpx.AsyncClient(base_url="https://example.test", transport=httpx.MockTransport(handler))
    return InternalClient(http, max_retries=max_retries)


async def test_get_unwraps_data_envelope():
    client = make_client(lambda request: httpx.Response(200, json={"data": {"id": 7}}))
    assert await client.get(Item, "/item") == Item(id=7)


async def test_get_validates_list_types():
    client = make_client(lambda request: httpx.Response(200, json={"data": [{"id": 1}, {"id": 2}]}))
    assert await client.get(list[Item], "/items") == [Item(id=1), Item(id=2)]


async def test_no_content_returns_none():
    client = make_client(lambda request: httpx.Response(204))
    assert await client.get(Item, "/item") is None


async def test_error_response_raises_api_error_with_details():
    body = {"error": {"code": 4214, "message": "Ship is in transit", "data": {"secondsToArrival": 9},
                      "requestId": "r1"}}
    client = make_client(lambda request: httpx.Response(400, json=body))
    with pytest.raises(ApiError) as info:
        await client.get(Item, "/item")
    error = info.value
    assert (error.status_code, error.code, error.message, error.request_id) == (400, 4214, "Ship is in transit", "r1")
    assert error.data == {"secondsToArrival": 9}
    assert isinstance(error, httpx.HTTPStatusError)


async def test_error_without_json_body_still_raises():
    client = make_client(lambda request: httpx.Response(502, text="Bad Gateway"))
    with pytest.raises(ApiError) as info:
        await client.get(Item, "/item")
    assert info.value.status_code == 502 and info.value.code is None


async def test_429_is_retried_after_retry_after(monkeypatch):
    sleeps = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr("client.httpx_wrapping.internal_client.asyncio.sleep", fake_sleep)
    responses = iter([httpx.Response(429, headers={"Retry-After": "1.5"}, json={"error": {"code": 429}}),
                      httpx.Response(200, json={"data": {"id": 1}})])
    client = make_client(lambda request: next(responses))
    assert await client.get(Item, "/item") == Item(id=1)
    assert sleeps == [1.5]


async def test_429_gives_up_after_max_retries(monkeypatch):
    async def fake_sleep(seconds):
        pass

    monkeypatch.setattr("client.httpx_wrapping.internal_client.asyncio.sleep", fake_sleep)
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(429, json={"error": {"code": 429, "message": "slow down"}})

    with pytest.raises(ApiError) as info:
        await make_client(handler, max_retries=2).get(Item, "/item")
    assert info.value.status_code == 429
    assert len(calls) == 3


async def test_set_and_clear_auth_token():
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.headers.get("Authorization"))
        return httpx.Response(200, json={"data": {"id": 1}})

    client = make_client(handler)
    client.set_auth_token("abc")
    await client.get(Item, "/item")
    client.clear_auth_token()
    await client.get(Item, "/item")
    assert seen == ["Bearer abc", None]
    assert client.token is None


def paged_handler(total: int, requested: list, page_size: int | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        page = int(request.url.params["page"])
        limit = page_size or int(request.url.params["limit"])
        requested.append((page, int(request.url.params["limit"])))
        start = (page - 1) * limit
        items = [{"id": i} for i in range(start, min(start + limit, total))]
        return httpx.Response(200, json={"data": items, "meta": {"total": total, "page": page, "limit": limit}})

    return handler


async def test_paginated_list_fetches_all_pages_at_max_page_size():
    pages = []
    client = make_client(paged_handler(total=45, requested=pages))
    items = await client.get_paginated_list(Item, "/items")
    assert [i.id for i in items] == list(range(45))
    assert pages == [(1, PAGE_LIMIT), (2, PAGE_LIMIT), (3, PAGE_LIMIT)]


@pytest.mark.parametrize("max_count", [None, -1])
async def test_paginated_list_without_limit(max_count):
    client = make_client(paged_handler(total=5, requested=[], page_size=2))
    assert len(await client.get_paginated_list(Item, "/items", max_count=max_count)) == 5


async def test_paginated_list_respects_max_count():
    pages = []
    client = make_client(paged_handler(total=100, requested=pages, page_size=2))
    items = await client.get_paginated_list(Item, "/items", max_count=3)
    assert [i.id for i in items] == [0, 1, 2]
    assert [page for page, _ in pages] == [1, 2]


async def test_paginated_list_stops_on_empty_page():
    """If the total shrinks between pages the loop must not spin forever."""
    def handler(request):
        page = int(request.url.params["page"])
        data = [{"id": page}] if page == 1 else []
        return httpx.Response(200, json={"data": data, "meta": {"total": 50, "page": page, "limit": 20}})

    assert await make_client(handler).get_paginated_list(Item, "/items") == [Item(id=1)]


async def test_paginated_list_keeps_extra_params():
    seen = []

    def handler(request):
        seen.append(request.url.params.multi_items())
        return httpx.Response(200, json={"data": [], "meta": {"total": 0, "page": 1, "limit": 20}})

    await make_client(handler).get_paginated_list(Item, "/items", params={"traits": ["A", "B"], "type": None})
    assert seen == [[("traits", "A"), ("traits", "B"), ("page", "1"), ("limit", "20")]]


async def test_post_sends_json_object_not_double_encoded_string():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"data": {"id": 1}})

    await make_client(handler).post(Item, "/item", Item(id=3))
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


async def test_post_without_body_sends_no_content():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["body"] = request.content
        return httpx.Response(200, json={"data": {"id": 1}})

    await make_client(handler).post(Item, "/item")
    assert seen["body"] == b""
