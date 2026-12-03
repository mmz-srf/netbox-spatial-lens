"""
The locations drawn on floors, as areas to draw.

An area holds everything in its location and under it, so a building's racks are those of its
storeys and rooms. All areas of all floors are read at once, one query per kind of object.
"""

from collections.abc import Iterable, Sequence

from dcim.models import Location, Rack
from django.urls import reverse

from netbox_spatial_lens.colouring import NO_READING
from netbox_spatial_lens.geometry import MAX_OUTLINE_CORNERS, PlacedArea
from netbox_spatial_lens.models import Floor, LocationPlacement
from netbox_spatial_lens.rack_colourings import floor_power_utilisation, floor_space_utilisation

__all__ = (
    'build_areas',
    'colour_areas',
    'editor_config',
    'placeable_locations',
    'racks_under',
)


def _descendants(locations: Iterable) -> dict[int, set[int]]:
    """Each location's id and the ids of every location under it, from one read of the tree."""
    locations = list(locations)
    parents = dict(
        Location.objects.filter(site__in={location.site_id for location in locations})
        .order_by()
        .values_list('pk', 'parent_id')
    )
    wanted = {location.pk for location in locations}
    under: dict[int, set[int]] = {pk: {pk} for pk in wanted}
    for pk in parents:
        ancestor = parents[pk]
        while ancestor is not None:
            if ancestor in wanted:
                under[ancestor].add(pk)
            ancestor = parents.get(ancestor)
    return under


def racks_under(locations: Iterable, racks=None) -> dict[int, list]:
    """The racks in each location and every location under it, by location id; `racks` is what the reader may see."""
    under = _descendants(locations)
    every = set().union(*under.values()) if under else set()
    base = Rack.objects.all() if racks is None else racks
    found = list(base.filter(location_id__in=every).select_related('role', 'tenant', 'location'))
    result: dict[int, list] = {pk: [] for pk in under}
    for pk, inside in under.items():
        result[pk] = [rack for rack in found if rack.location_id in inside]
    return result


def build_areas(
    floors: Sequence, colouring, racks=None, locations=None, measure=False, user=None
) -> dict[int, list[PlacedArea]]:
    """
    The areas of several floors, by floor id, coloured by `colouring` of the locations level, or by none.

    `racks`, `locations` and `user` are what the reader may see, and nothing else is drawn or counted.
    `measure` walks space and power once over the racks under every area, as `build_layouts` does.
    """
    floors = list(floors)
    placements = LocationPlacement.objects.filter(floor__in=floors).select_related('location', 'location__tenant')
    # The outline is the plugin's own object, and a reader may be allowed the location but not it.
    if user is not None:
        placements = placements.restrict(user, 'view')
    if locations is not None:
        placements = placements.filter(location__in=locations)
    placements = list(placements)
    by_floor: dict[int, list] = {floor.pk: [] for floor in floors}
    if not placements:
        return by_floor

    placed_locations = {placement.location.pk: placement.location for placement in placements}
    contents = racks_under(placed_locations.values(), racks)

    # A click leads inside: to the floor drawn of the location where there is exactly one, and to
    # its own tab, which files every floor under it, where there are several or none.
    drawn: dict[int, list] = {}
    plans = Floor.objects.all() if user is None else Floor.objects.restrict(user, 'view')
    for floor in plans.filter(location__in=placed_locations).only('pk', 'location_id'):
        drawn.setdefault(floor.location_id, []).append(floor)

    for placement in placements:
        location = placement.location
        opens = drawn.get(location.pk, [])
        url = opens[0].get_absolute_url() if len(opens) == 1 else reverse('dcim:location_lens', args=[location.pk])
        by_floor[placement.floor_id].append(
            PlacedArea(
                placement=placement,
                location=location,
                points=placement.points,
                value=NO_READING,
                url=url,
                area_facts=_area_facts(location, contents[location.pk], len(opens)),
                racks=contents[location.pk],
            )
        )

    if colouring and measure:
        every = list({rack.pk: rack for inside in contents.values() for rack in inside}.values())
        floor_space_utilisation(every)
        floor_power_utilisation(every)
    if colouring:
        scopes = {floor.pk: floor for floor in floors}
        for floor_id, areas in by_floor.items():
            colour_areas(areas, colouring, scope=scopes[floor_id], user=user)
    return by_floor


def colour_areas(areas: Sequence[PlacedArea], colouring, scope=None, user=None) -> None:
    """Colour the areas of one floor, `scope`, by `colouring`, in place."""
    if not areas:
        return
    readings = colouring.evaluate(
        [area.location for area in areas],
        scope=scope,
        user=user,
        racks={area.location.pk: area.racks for area in areas},
    )
    for area in areas:
        area.value = readings[area.location.pk]
        area.band = area.value.band


def _area_facts(location, racks: list, floor_count: int) -> list[tuple[str, str]]:
    """What the hover card lists of a location: only what is recorded."""
    facts = [('Racks', str(len(racks)))]
    if floor_count:
        facts.append(('Floors', str(floor_count)))
    if location.tenant:
        facts.append(('Tenant', str(location.tenant)))
    if location.facility:
        facts.append(('Facility', location.facility))
    return facts


def placeable_locations(floor, locations=None):
    """
    The next level down not on the floor yet: a site's buildings, a building's storeys, a storey's rooms.

    One level, so the list stays short on a site of a thousand rooms; the API places any location.
    """
    base = Location.objects.all() if locations is None else locations
    if floor.location_id:
        offered = base.filter(parent_id=floor.location_id)
    elif floor.site_id:
        offered = base.filter(site_id=floor.site_id, parent__isnull=True)
    else:
        return base.none()
    # Every placement on the floor, those the reader may not see too: a location is placed once.
    return offered.exclude(lens_placements__floor=floor).order_by('name')


def editor_config(floor, user) -> dict:
    """What the area editor's script is told: where to save, what it may do, and the outline rules."""
    return {
        'floorId': floor.pk,
        'placementsUrl': reverse('plugins-api:netbox_spatial_lens-api:locationplacement-list'),
        'canAdd': user.has_perm('netbox_spatial_lens.add_locationplacement'),
        'canDelete': user.has_perm('netbox_spatial_lens.delete_locationplacement'),
        'maxCorners': MAX_OUTLINE_CORNERS,
        # A new area is a sixth of the floor's smaller side, at least a metre, and never wider than the floor.
        'side': min(max(100, min(floor.width_cm, floor.depth_cm) / 6), floor.width_cm, floor.depth_cm),
    }
