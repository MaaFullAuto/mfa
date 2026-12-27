"""Pure account decisions over frozen inputs. Results can be persisted as JSON."""

from .audit import audit_infrast, needs_audit
from .copilot import cleared_stages, formation, plan_clearance
from .fight import plan_fight, plan_shop
from .infrast import resolve_infrast, select_plan
from .observations import inventory, material_target
from .processing import plan_processing
from .recruit import plan_recruit, recruit_params
from .sss import active_maps, plan_sss

__all__ = [
    "active_maps",
    "audit_infrast",
    "cleared_stages",
    "formation",
    "inventory",
    "material_target",
    "needs_audit",
    "plan_clearance",
    "plan_fight",
    "plan_processing",
    "plan_recruit",
    "plan_shop",
    "plan_sss",
    "recruit_params",
    "resolve_infrast",
    "select_plan",
]
