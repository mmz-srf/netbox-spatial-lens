"""
Read the plans of netbox-map into spatial-lens.

A site plan and a building section drawn in netbox-map lead to the next level down through
"floor plan link" tiles. This puts each link on the matching spatial-lens floor as an area of the
location the linked plan is bound to, so the site plan colours its buildings and opens their
floors. It also brings a plan's background image to a floor that has none, and with --racks the
rack tiles to racks that stand on no floor yet.

It only adds. A location already on a floor, a rack already placed and a floor that already has
a background are left as they are, so it can run again after netbox-map gains a plan. Nothing is
written without --commit; without it the command says what it would do.

The scale comes from the spatial-lens floor: netbox-map's grid has none, so the floor's width over
the grid's width is the size of a cell. A plan with no matching floor is reported, not created.
Like the other commands, it writes no change log entries.
"""

import os
from collections import Counter

from django.apps import apps
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Q

from netbox_spatial_lens.integrations.netbox_map import match_floor, tile_centre, tile_outline
from netbox_spatial_lens.models import LAYER_IMAGE_FORMATS, Floor, FloorLayer, LocationPlacement, RackPlacement

LINK = 'floorplan_link'
RACK = 'rack'
IMAGE_EXTENSIONS = {extension for extensions in LAYER_IMAGE_FORMATS.values() for extension in extensions}


class Command(BaseCommand):
    help = (
        "Put netbox-map's floor plan links on the spatial-lens floors as locations, and bring its "
        'background images to floors that have none. Nothing is written without --commit.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--site', action='append', default=[], help='Only the plans of this site, by name.')
        parser.add_argument(
            '--racks',
            action='store_true',
            help='Also place the racks of rack tiles that stand on no floor yet.',
        )
        parser.add_argument('--no-layers', action='store_true', help='Leave the background images out.')
        parser.add_argument('--commit', action='store_true', help='Write the changes. Without it, only report.')

    def handle(self, *args, **options):
        if not apps.is_installed('netbox_map'):
            raise CommandError('netbox-map is not installed, so there is nothing to read.')
        from netbox_map.models import FloorPlan

        commit = options['commit']
        plans = FloorPlan.objects.select_related('site', 'location').prefetch_related(
            'tiles__linked_floorplan__location', 'tiles__assigned_object_type'
        )
        floors = Floor.objects.select_related('site', 'location').prefetch_related('layers')
        if options['site']:
            plans = plans.filter(site__name__in=options['site'])
            floors = floors.filter(Q(site__name__in=options['site']) | Q(location__site__name__in=options['site']))
        floors = list(floors)
        self.verbose = options['verbosity'] > 1

        self.done = Counter()
        self.unmatched = []
        self.placed_areas = set(LocationPlacement.objects.values_list('floor_id', 'location_id'))
        self.placed_racks = set(RackPlacement.objects.values_list('rack_id', flat=True))
        self.layered = {floor.pk for floor in floors if floor.layers.all()}

        with transaction.atomic():
            for plan in plans:
                floor = match_floor(plan, floors)
                if floor is None:
                    self.unmatched.append(plan)
                    continue
                self.done['plans read'] += 1
                if not options['no_layers']:
                    self.background(plan, floor, commit)
                for tile in plan.tiles.all():
                    if tile.tile_type == LINK:
                        self.link(tile, plan, floor, commit)
                    elif tile.tile_type == RACK and options['racks']:
                        self.rack(tile, plan, floor, commit)

        self.report(commit)

    def background(self, plan, floor, commit):
        """The plan's image as a layer over the whole floor, for a floor that has no background."""
        if not plan.background_image or floor.pk in self.layered:
            return
        name = os.path.basename(plan.background_image.name)
        if name.rsplit('.', 1)[-1].lower() not in IMAGE_EXTENSIONS:
            self.done['backgrounds that are not an image, such as a PDF'] += 1
            return
        self.layered.add(floor.pk)
        self.done['backgrounds added' if commit else 'backgrounds to add'] += 1
        if not commit:
            return
        with plan.background_image.open('rb') as source:
            content = ContentFile(source.read(), name=name)
        layer = FloorLayer(
            floor=floor,
            name=f'netbox-map {name}'[:100],
            file=content,
            x=0,
            y=0,
            width=round(floor.width_cm, 1),
            height=round(floor.depth_cm, 1),
        )
        layer.full_clean()
        layer.save()

    def link(self, tile, plan, floor, commit):
        """A link to the plan of a location inside this one, as an area of that location."""
        target = tile.linked_floorplan.location if tile.linked_floorplan else None
        if target is None:
            self.done['links to a plan of a whole site'] += 1
            return
        if (floor.pk, target.pk) in self.placed_areas:
            self.done['locations already on their floor'] += 1
            return
        area = LocationPlacement(floor=floor, location=target, points=tile_outline(tile, plan, floor))
        try:
            area.full_clean(validate_unique=False)
        except ValidationError:
            # Mostly the way back up, such as "← Areal" on a building's plan.
            self.done['links to a location not inside the plan'] += 1
            return
        self.placed_areas.add((floor.pk, target.pk))
        self.done['locations placed' if commit else 'locations to place'] += 1
        if commit:
            area.save()

    def rack(self, tile, plan, floor, commit):
        """A rack tile as a placement, for a rack that stands on no floor yet."""
        kind = tile.assigned_object_type
        if kind is None or kind.model != 'rack' or not tile.assigned_object_id:
            return
        if tile.assigned_object_id in self.placed_racks:
            self.done['racks already placed'] += 1
            return
        x, y, rotation = tile_centre(tile, plan, floor)
        placement = RackPlacement(floor=floor, rack_id=tile.assigned_object_id, x=x, y=y, rotation=rotation)
        try:
            placement.full_clean(validate_unique=False)
        except ValidationError:
            self.done['racks not in the location of the floor'] += 1
            return
        self.placed_racks.add(tile.assigned_object_id)
        self.done['racks placed' if commit else 'racks to place'] += 1
        if commit:
            placement.save()

    def report(self, commit):
        for label, count in sorted(self.done.items()):
            self.stdout.write(f'{count:6}  {label}')
        if self.unmatched:
            self.stdout.write(f'{len(self.unmatched):6}  plans with no matching floor')
            if self.verbose:
                for plan in self.unmatched:
                    where = plan.location or plan.site
                    self.stdout.write(f'        {plan.name} ({where})')
        if not commit:
            self.stdout.write(self.style.WARNING('Nothing was written. Run again with --commit to write it.'))
