import asyncio
from typing import Any, Mapping, Type, TypeVar

from httpx import AsyncClient, Response
from pydantic import BaseModel, RootModel, TypeAdapter

from client.errors import ApiError
from models.api import Meta

T = TypeVar("T")

PAGE_LIMIT = 20
"""The largest page size the API accepts."""

QueryParams = Mapping[str, Any]


class Envelope(BaseModel):
    """The ``{"data": ..., "meta": ...}`` wrapper the API puts around almost every response body."""

    data: Any
    meta: Meta | None = None


class InternalClient:
    """Thin layer over ``httpx.AsyncClient``: auth, the response envelope, errors, 429 retries and pagination."""

    def __init__(self, client: AsyncClient, max_retries: int = 3):
        """
        :param max_retries: How many times a request answered with 429 Too Many Requests is retried, after waiting
            for the ``Retry-After`` the server sends.
        """
        self._client = client
        self.max_retries = max_retries
        self.token: str | None = None

    def set_auth_token(self, token: str):
        self.token = token
        self._client.headers["Authorization"] = f"Bearer {token}"

    def clear_auth_token(self):
        self.token = None
        self._client.headers.pop("Authorization", None)

    async def aclose(self):
        await self._client.aclose()

    async def request(self, method: str, url: str, *, json: BaseModel | None = None,
                      params: QueryParams | None = None) -> Response:
        body = None if json is None else json.model_dump(mode="json", exclude_none=True)
        params = None if params is None else {k: v for k, v in params.items() if v is not None}
        for attempt in range(self.max_retries + 1):
            response = await self._client.request(method, url, json=body, params=params)
            if response.status_code != 429 or attempt == self.max_retries:
                break
            await asyncio.sleep(_retry_after(response))
        if response.is_error:
            raise ApiError.from_response(response)
        return response

    async def call(self, response_type: Type[T] | Any, method: str, url: str, *, json: BaseModel | None = None,
                   params: QueryParams | None = None) -> T:
        """Send a request and validate the ``data`` field of the envelope as ``response_type``.

        ``response_type`` can be any type pydantic understands, e.g. ``Ship`` or ``list[ShipMount]``.
        Returns ``None`` for a 204 No Content response.
        """
        data, _ = await self.call_with_meta(response_type, method, url, json=json, params=params)
        return data

    async def call_with_meta(self, response_type: Type[T] | Any, method: str, url: str, *,
                             json: BaseModel | None = None, params: QueryParams | None = None) -> tuple[T, Meta | None]:
        response = await self.request(method, url, json=json, params=params)
        if response.status_code == 204 or not response.content:
            return None, None
        envelope = Envelope.model_validate(response.json())
        return TypeAdapter(response_type).validate_python(envelope.data), envelope.meta

    async def call_raw(self, response_type: Type[T], method: str, url: str) -> T:
        """For the few endpoints whose body is not wrapped in the ``data`` envelope."""
        response = await self.request(method, url)
        return TypeAdapter(response_type).validate_python(response.json())

    async def get(self, response_type: Type[T] | Any, url: str, params: QueryParams | None = None) -> T:
        return await self.call(response_type, "GET", url, params=params)

    async def post(self, response_type: Type[T] | Any, url: str, req_data: BaseModel | None = None) -> T:
        return await self.call(response_type, "POST", url, json=req_data)

    async def patch(self, response_type: Type[T] | Any, url: str, req_data: BaseModel | None = None) -> T:
        return await self.call(response_type, "PATCH", url, json=req_data)

    async def get_paginated_list(self, response_item_type: Type[T], url: str,
                                 params: QueryParams | None = None, max_count: int | None = None) -> list[T]:
        """Fetch every page of a paginated endpoint, or only as many items as ``max_count`` asks for.

        A negative ``max_count`` is treated like ``None`` (no limit).
        """
        if max_count is not None and max_count < 0:
            max_count = None
        list_type = RootModel[list[response_item_type]]
        items: list[T] = []
        page = 1
        while max_count is None or len(items) < max_count:
            page_params = {**(params or {}), "page": page, "limit": PAGE_LIMIT}
            page_items, meta = await self.call_with_meta(list_type, "GET", url, params=page_params)
            items.extend(page_items.root)
            if not page_items.root or meta is None or len(items) >= meta.total:
                break
            page += 1
        return items if max_count is None else items[:max_count]


def _retry_after(response: Response) -> float:
    try:
        return max(float(response.headers.get("Retry-After", 1)), 0)
    except ValueError:
        return 1
