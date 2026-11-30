"""Bind an authenticated client's retry key to one exact submission."""

from dataclasses import dataclass
from hashlib import sha256
import json
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import Field


AdmissionKey = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,100}$")]


class AdmissionConflict(ValueError):
    """A retry key already belongs to a different submission."""


@dataclass(frozen=True)
class DirectAdmission:
    task_id: str
    fingerprint: str

    @classmethod
    def bind(cls, owner: str, route: Literal["task", "harness"], key: str, **intent):
        scoped_key = json.dumps([owner, route, key], separators=(",", ":"))
        task_id = str(uuid5(NAMESPACE_URL, "kingdom-direct-admission:" + scoped_key))
        canonical = json.dumps(intent, sort_keys=True, separators=(",", ":"), allow_nan=False)
        fingerprint = "direct-v1:" + sha256(canonical.encode()).hexdigest()
        return cls(task_id, fingerprint)
