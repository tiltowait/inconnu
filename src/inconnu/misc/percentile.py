"""misc/percentile.py - Roll a percentile."""

import inconnu
from ctx import AppCtx


async def percentile(ctx: AppCtx, ceiling: int):
    """Roll between 1 and the ceiling, which /random's option keeps at 2 or more."""
    result = inconnu.random(ceiling)
    await ctx.respond(f"Rolling 1-{ceiling}: **{result}**")
