from typing import Callable, Dict, List, Tuple, Type, TypeVar

import httpx_auth
from httpx import AsyncBaseTransport, AsyncClient, Request, Response
from pydantic import BaseModel, RootModel

from client.httpx_wrapping.connection import Connection, http_client
from client.scheduler import ApiScheduler
from models.data import Data
from models.meta import Meta


class InternalClient:
    T = TypeVar('T', bound=BaseModel)

    _connection: Connection

    def __init__(self, client: AsyncClient, scheduler: ApiScheduler | None = None,
                 renew: Callable[[], AsyncClient] | None = None):
        """
        :param renew: Makes a client like `client`, to replace one whose connection pool is stuck (connection.py).
        :param scheduler: When given, every request waits for its turn in this rate-limited queue.
            Without one, requests are sent immediately (useful for scripts and tests).
        """
        self._connection = Connection(client, renew)
        self._scheduler = scheduler

    @classmethod
    def to(cls, base_url: str, scheduler: ApiScheduler | None = None,
           transport: AsyncBaseTransport | None = None) -> "InternalClient":
        """One for the game API at `base_url`, which renews a stuck connection pool (not with a test transport)."""
        def new_http() -> AsyncClient:
            return http_client(base_url, transport)

        return cls(new_http(), scheduler, renew=None if transport else new_http)

    async def aclose(self) -> None:
        await self._connection.aclose()

    async def _send(self, method: str, url: str, **kwargs) -> Response:
        request: Request = self._connection.client.build_request(method, url, **kwargs)
        if self._scheduler is None:
            return await self._connection.send(request)
        return await self._scheduler.submit(lambda: self._connection.send(request),
                                            description=f"{method} {request.url.path}")

    def set_auth_token(self, token: str):
        self._connection.client.auth = httpx_auth.HeaderApiKey(f"Bearer {token}", "Authorization")

    def clear_auth_token(self):
        self._connection.client.auth = None

    async def post_data(self, response_type: Type[T], url: str, req_data: BaseModel) -> T:
        req_content: Data = Data(data=req_data)
        return await self.post(response_type, url, req_content)

    async def post(self, response_type: Type[T], url: str, req_data: BaseModel | dict | None = None) -> T:
        """`req_data`: a model (serialized with `exclude_none`), or a dict sent verbatim (e.g. a survey)."""
        if req_data is None or isinstance(req_data, dict):
            req_json = req_data
        else:
            req_json = req_data.model_dump(mode="json", exclude_none=True)
        response: Response = await self._send("POST", url, json=req_json)
        return InternalClient._extract_data_from_response(response_type, response)

    async def patch(self, response_type: Type[T], url: str, req_data: BaseModel | None = None) -> T:
        req_json = None if req_data is None else req_data.model_dump(mode="json", exclude_none=True)
        response: Response = await self._send("PATCH", url, json=req_json)
        return InternalClient._extract_data_from_response(response_type, response)

    async def get(self, response_type: Type[T], url: str, params: Dict[str, str] = None) -> T:
        response: Response = await self._send("GET", url, params=params)
        return InternalClient._extract_data_from_response(response_type, response)

    async def get_or_none(self, response_type: Type[T], url: str, params: Dict[str, str] = None) -> T | None:
        """Like `get`, but a 204 No Content answer (e.g. a ship without a cooldown) is None."""
        response: Response = await self._send("GET", url, params=params)
        if response.status_code == 204:
            return None
        return InternalClient._extract_data_from_response(response_type, response)

    async def get_paginated_list(self, response_item_type: Type[T], url: str,
                                 params: Dict[str, str] = None, max_count: int = -1) -> List[T]:
        items, _total = await self.get_paginated_list_with_total(response_item_type, url, params, max_count)
        return items

    async def get_paginated_list_with_total(self, response_item_type: Type[T], url: str,
                                            params: Dict[str, str] = None,
                                            max_count: int = -1) -> Tuple[List[T], int]:
        """Like `get_paginated_list`, plus `meta.total` of the first page (how many items the query has)."""
        response_type = self._get_list_model(response_item_type)
        items, meta = await self.get_with_meta(response_type, url=url, params=params)
        count = meta.total if not 0 <= max_count <= meta.total else max_count
        item_list = await self._more_pages(response_type, url, params, items.root, count)
        return item_list[:count], meta.total

    async def _more_pages(self, response_type: Type[T], url: str, params: Dict[str, str] | None, items: list,
                          count: int) -> list:
        """Fetch pages 2, 3, ... into `items` until it holds `count` items."""
        next_page = 2
        while len(items) < count:
            page = await self.get(response_type, url, {**(params or {}), "page": str(next_page)})
            if not page.root:  # the list shrank while paging: stop rather than ask for empty pages forever
                break
            items.extend(page.root)
            next_page += 1
        return items

    async def get_with_meta(self, response_type: Type[T], url: str, params: Dict[str, str] = None) -> Tuple[T, Meta]:
        response: Response = await self._send("GET", url, params=params)
        return InternalClient._extract_data_and_meta_from_response(response_type, response)

    @staticmethod
    def _get_list_model(item_model: Type[T]):
        class ListModel(RootModel):
            root: List[item_model]

        return ListModel

    @staticmethod
    def _extract_data_and_meta_from_response(response_type: Type[T], response: Response) -> Tuple[T, Meta]:
        response.raise_for_status()
        response_json: str = response.json()
        response_content: Data = Data.model_validate(response_json)
        return response_type.model_validate(response_content.data), response_content.meta

    @staticmethod
    def _extract_data_from_response(response_type: Type[T], response: Response) -> T:
        data, meta = InternalClient._extract_data_and_meta_from_response(response_type, response)
        return data
