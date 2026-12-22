"""Durable ledger for dry-run publication.

It lives in ``action_sandbox_effects``, the table the action plane's sandbox already uses and no real provider reads.
A dry run is therefore read back from storage, by any process, and not from the memory of the code that "sent" it.
Nothing recorded here was delivered anywhere.
"""

from __future__ import annotations

from collections.abc import Iterator, MutableMapping
from typing import Optional

from services.langgraph.agency.project_os.publishing import ProviderResult
from services.langgraph.persistence import actions as store

PROVIDER = "publication:dry-run"
_SENT, _WITHDRAWN = "PUBLISHED", "WITHDRAWN"


class SandboxLedger(MutableMapping[str, ProviderResult]):
    """One tenant's dry-run posts by idempotency key. A withdrawn key reads as absent and is never reused."""

    def __init__(self, tenant_id: str):
        self.tenant_id = tenant_id

    def _row(self, key: str) -> Optional[dict]:
        row = store.sandbox_get(tenant_id=self.tenant_id, provider=PROVIDER, idempotency_key=key)
        return row if row is not None and row["state"] == _SENT else None

    def __getitem__(self, key: str) -> ProviderResult:
        row = self._row(key)
        if row is None:
            raise KeyError(key)
        return ProviderResult(external_ref=row["body"]["external_ref"], observed=row["body"]["observed"])

    def __setitem__(self, key: str, result: ProviderResult) -> None:
        observed = dict(result.observed)
        store.sandbox_put(tenant_id=self.tenant_id, provider=PROVIDER, operation="publish", idempotency_key=key,
                          target_ref=str(observed.get("channel") or ""), payload_hash=str(observed.get("request_hash") or ""),
                          state=_SENT, body={"external_ref": result.external_ref, "observed": observed})

    def __delitem__(self, key: str) -> None:
        row = self._row(key)
        if row is None:
            raise KeyError(key)
        store.sandbox_set_state(row["effect_id"], _WITHDRAWN, expected_state=_SENT)

    def __iter__(self) -> Iterator[str]:
        return (row["idempotency_key"] for row in store.sandbox_list(self.tenant_id, provider=PROVIDER) if row["state"] == _SENT)

    def __len__(self) -> int:
        return sum(1 for _ in self)
