"""Pydantic DTOs exposed over HTTP."""

from pydantic import BaseModel

from fintrack.domain.services import HealthState


class HealthResponse(BaseModel):
    status: HealthState
