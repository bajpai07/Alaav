"""Expiry Lambda: (a) one-time EventBridge Scheduler event for one hold, (b) 1-minute sweeper safety net."""
import os
import sys
import time

_SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
if os.path.isdir(_SRC) and _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from alaav.errors import AlaavError                                  # noqa: E402
from alaav.log import log                                            # noqa: E402


def make_handler(flow):
    def handle(event, context=None):
        try:
            if "hold_id" in event:                                    # scheduler payload: ids + version only
                return flow.expire(str(event["hold_id"]), int(event["expected_version"]))
            return flow.sweep()
        except AlaavError as e:
            log("expiry_handler_error", code=e.code)
            raise
    return handle


_cached = None


def handler(event, context):
    global _cached
    if _cached is None:
        import boto3
        from alaav.config import Config
        from alaav.engine import Engine
        from alaav.flow import Flow
        cfg = Config.from_env()
        flow = Flow(Engine(cfg.table, cfg.region), boto3.client("scheduler", region_name=cfg.region), cfg,
                    lambda: int(time.time()))
        _cached = make_handler(flow)
    return _cached(event, context)
