from typing import Optional

from pydantic import BaseModel

from models.meta import Meta


class Data(BaseModel):
    data: object
    meta: Optional[Meta] = None
