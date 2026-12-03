"""
Reading the plans of netbox-map.

netbox-map draws a plan as a grid of tiles over a background image stretched to the grid. A
"floor plan link" tile is a label on the plan that opens another plan, which is how a site plan
leads to its buildings and a building's section to its storeys; a rack tile stands for a rack.
Its plans have no scale: a tile is a cell of the grid, not a size in the room.

Imported, a plan becomes the spatial-lens floor bound to the same site or location, its image a
background layer stretched over the whole floor, a link tile an area of the location the linked
plan is bound to, and a rack tile a rack placement. The floor gives the scale: its width over the
grid's width is the size of a cell.

This module never imports netbox_map. It is handed objects with the fields it reads, so it tests
against stand-ins, and `lens_import_netbox_map` is the only place that touches the plugin.
"""

from collections.abc import Sequence

from netbox_spatial_lens.geometry import rectangle_outline

__all__ = (
    'match_floor',
    'tile_centre',
    'tile_outline',
)


def match_floor(plan, floors: Sequence):
    """
    The floor a netbox-map plan is a drawing of, or None.

    The floor bound to the same location, or for a plan of a whole site the floor bound to the
    site itself. Where there are several, the one with the plan's name; where none has it, none,
    because a plan put on the wrong floor is worse than one left to place by hand.
    """
    if plan.location_id:
        bound = [floor for floor in floors if floor.location_id == plan.location_id]
    else:
        bound = [floor for floor in floors if floor.site_id == plan.site_id and not floor.location_id]
    if len(bound) == 1:
        return bound[0]
    named = [floor for floor in bound if floor.name == plan.name]
    return named[0] if len(named) == 1 else None


def _cell(plan, floor) -> tuple[float, float]:
    """The size of a grid cell on the floor, in centimetres, across and down."""
    return floor.width_cm / plan.grid_width, floor.depth_cm / plan.grid_height


def tile_outline(tile, plan, floor) -> list[list[float]]:
    """A tile as a rectangle on the floor, in centimetres, cut to the floor's edges."""
    across, down = _cell(plan, floor)
    left = min(tile.x_position * across, floor.width_cm)
    top = min(tile.y_position * down, floor.depth_cm)
    right = min((tile.x_position + tile.width) * across, floor.width_cm)
    bottom = min((tile.y_position + tile.height) * down, floor.depth_cm)
    return [[round(x, 1), round(y, 1)] for x, y in rectangle_outline(left, top, right - left, bottom - top)]


def tile_centre(tile, plan, floor) -> tuple[float, float, float]:
    """A tile's centre on the floor, in centimetres, and its turn in degrees: where a rack stands."""
    across, down = _cell(plan, floor)
    x = (tile.x_position + tile.width / 2) * across
    y = (tile.y_position + tile.height / 2) * down
    return round(x, 1), round(y, 1), float(tile.orientation or 0) % 360
