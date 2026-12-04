"""The first admin key, from PRIOR_BOOTSTRAP_ADMIN_KEY.

The value is hashed by the store and never read back. A store that already holds
a key is left alone, so a restart is a no-op.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import datetime, timezone

from prior.core.errors import PriorError
from prior.core.models import ApiKey
from prior.store.sqlite import Store

BOOTSTRAP_ENV = "PRIOR_BOOTSTRAP_ADMIN_KEY"
BOOTSTRAP_NAME = "bootstrap"
BOOTSTRAP_AGENT = "ag_bootstrap"
_ENV_FOR_TOKEN = (("pr_live_", "live"), ("pr_test_", "test"))


def bootstrap_admin_key(
    store: Store,
    *,
    environ: Mapping[str, str] | None = None,
    now: datetime | None = None,
) -> ApiKey | None:
    """Store the bootstrap token once. Returns the key written, or None when there is nothing to do."""
    source = os.environ if environ is None else environ
    token = (source.get(BOOTSTRAP_ENV) or "").strip()
    if not token or store.key_count() > 0:
        return None
    env = next((name for prefix, name in _ENV_FOR_TOKEN if token.startswith(prefix)), None)
    if env is None:
        raise PriorError(
            "invalid_request",
            f"{BOOTSTRAP_ENV} must hold a pr_live_ or pr_test_ token",
            field=BOOTSTRAP_ENV,
        )
    key, _secret = store.issue_key(
        name=BOOTSTRAP_NAME,
        env=env,
        scopes=("admin",),
        agent_id=BOOTSTRAP_AGENT,
        synthetic=False,
        now=now or datetime.now(timezone.utc),
        secret=token,
    )
    return key


def open_store(path: str, *, environ: Mapping[str, str] | None = None) -> Store:
    """Open a local store and let the bootstrap key land if the store is empty."""
    store = Store(path)
    try:
        bootstrap_admin_key(store, environ=environ)
    except BaseException:
        store.close()
        raise
    return store
