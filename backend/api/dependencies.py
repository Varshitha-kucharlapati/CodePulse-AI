from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine


def database_engine(request: Request) -> Engine:
    return request.app.state.auth_engine


Database = Annotated[Engine, Depends(database_engine)]


def active_model(request: Request):
    return request.app.state.ci_model
