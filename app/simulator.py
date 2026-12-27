"""Moves orders through their lifecycle in the background.

It sleeps while no order is open, so an idle app does not keep the database awake.
"""
import asyncio
import logging
import time

from sqlalchemy import select, update

from . import config
from .db import Order, OrderEvent, session

FLOW = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CANCELLABLE = ("PLACED", "ACCEPTED")
_open_orders = True  # assume yes at startup, the first tick finds out


def wake() -> None:
    global _open_orders
    _open_orders = True


def has_open_orders() -> bool:
    return _open_orders


def move(s, order_id: str, from_statuses, to_status: str, at: float) -> bool:
    """Change status only if it is still what we expect, so cancel and simulator cannot both win."""
    changed = s.execute(update(Order).where(Order.id == order_id, Order.status.in_(from_statuses))
                        .values(status=to_status, status_at=at)).rowcount == 1
    if changed:
        s.add(OrderEvent(order_id=order_id, status=to_status, at=at))
    return changed


def tick(now: float | None = None) -> int:
    """Advance every due order. Returns how many orders are still open.

    An order that is several steps behind (the server was asleep) catches up in one tick.
    """
    now = now or time.time()
    still_open = 0
    with session() as s:
        for order in s.execute(select(Order.id, Order.status, Order.status_at)
                               .where(Order.status.in_(FLOW[:-1]))).all():
            status, at = order.status, order.status_at
            while status != "DELIVERED" and at + config.SIM_STEP_SECONDS <= now:
                next_status, at = FLOW[FLOW.index(status) + 1], at + config.SIM_STEP_SECONDS
                if not move(s, order.id, [status], next_status, at):
                    break
                status = next_status
            still_open += status != "DELIVERED"
    return still_open


async def run() -> None:
    global _open_orders
    while True:
        if _open_orders:
            _open_orders = False  # cleared first, so an order placed during the tick is not missed
            try:
                if await asyncio.to_thread(tick):
                    _open_orders = True
            except Exception:
                logging.exception("Simulator tick failed, will retry")
                _open_orders = True
        await asyncio.sleep(2)
