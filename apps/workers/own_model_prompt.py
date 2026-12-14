"""The prompt size cost floors are struck at, measured again every hour (D-764, D-1097).

On an engine that runs on our own keys a minute's floor has our model's half in it, and that
half grows with the prompt. `billing/own_model_prompt` keeps the size for three hours; with
nothing refreshing it every floor is struck at the assumed size instead of what agents run.
"""

from __future__ import annotations

from typing import Any, Final

from calevate_shared.config import OWN_KEY_ENGINES

from apps.api.billing.own_model_prompt import refresh_prompt_basis
from apps.api.core.settings import get_settings
from apps.api.engine import get_engine

#: A minute no other walk over every client fires in (`tests/job_registration_test.py`).
MEASURE_MINUTE: Final = 54


async def measure_own_model_prompts(ctx: dict[str, Any]) -> str:
    """Nothing is stored unless every account was read: a size from part of them could only
    make a floor look lower than it is."""
    del ctx
    if get_settings().engine not in OWN_KEY_ENGINES:
        return "not_on_our_keys"
    return f"prompt={(await refresh_prompt_basis(get_engine())).source}"


__all__ = ["MEASURE_MINUTE", "measure_own_model_prompts"]
