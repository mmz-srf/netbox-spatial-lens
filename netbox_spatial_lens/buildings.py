"""
A site as buildings and storeys, read from its location tree.

NetBox has no type on a location, so the tree is read the way most estates file it: a root
location is a building, the level under it a storey, anything deeper a room on that storey. A
storey's place in its building is its `StoreyLevel`; one with no level comes last, by name, and a
root location with a level is a storey of a site with no building above its storeys.

Nothing here touches the database, so the rules test without one.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal

from netbox_spatial_lens.geometry import natural_key

__all__ = (
    'Building',
    'SiteIndex',
    'Storey',
    'group_floors',
)


@dataclass
class Storey:
    """One storey of a building, and the floors filed under it: its own plan and its rooms'."""

    location: object
    level: Decimal | None
    floors: list = field(default_factory=list)


@dataclass
class Building:
    """One building, its own plans (such as its section) and its storeys; `location` is None for no building."""

    location: object | None
    plans: list = field(default_factory=list)
    storeys: list[Storey] = field(default_factory=list)


@dataclass
class SiteIndex:
    """The floors of a site: its own plans, its buildings, and `loose` floors no visible location can name."""

    plans: list = field(default_factory=list)
    buildings: list[Building] = field(default_factory=list)
    loose: list = field(default_factory=list)


def _chain(location, locations: Mapping[int, object]) -> list | None:
    """The location and its ancestors, the root first, or None when an ancestor is not in `locations`."""
    chain = [location]
    while chain[0].parent_id is not None:
        parent = locations.get(chain[0].parent_id)
        if parent is None:
            return None
        chain.insert(0, parent)
    return chain


def group_floors(floors: Iterable, locations: Mapping[int, object], levels: Mapping[int, Decimal]) -> SiteIndex:
    """File each floor under the site, a building or a storey; `locations` and `levels` are the reader's, by id."""
    index = SiteIndex()
    buildings: dict[int | None, Building] = {}
    storeys: dict[int, Storey] = {}

    def building_of(location) -> Building:
        key = location.pk if location is not None else None
        if key not in buildings:
            buildings[key] = Building(location=location)
        return buildings[key]

    def storey_of(building: Building, location) -> Storey:
        if location.pk not in storeys:
            storeys[location.pk] = Storey(location=location, level=levels.get(location.pk))
            building.storeys.append(storeys[location.pk])
        return storeys[location.pk]

    for floor in floors:
        if floor.location_id is None:
            index.plans.append(floor)
            continue
        location = locations.get(floor.location_id)
        chain = _chain(location, locations) if location is not None else None
        if chain is None:
            index.loose.append(floor)
            continue
        root = chain[0]
        # A site that files its storeys at the top, with no building above them.
        if root.pk in levels:
            storey_of(building_of(None), root).floors.append(floor)
        elif len(chain) == 1:
            building_of(root).plans.append(floor)
        else:
            storey_of(building_of(root), chain[1]).floors.append(floor)

    for building in buildings.values():
        building.storeys.sort(key=_storey_order)
    index.buildings = sorted(
        buildings.values(),
        # The storeys of no building first, then the buildings by name.
        key=lambda b: (b.location is not None, natural_key(b.location.name if b.location else '')),
    )
    return index


def _storey_order(storey: Storey) -> tuple:
    """The top storey first, then the storeys with no level; a tie by name."""
    unknown = storey.level is None
    return (unknown, 0 if unknown else -storey.level, natural_key(storey.location.name))
