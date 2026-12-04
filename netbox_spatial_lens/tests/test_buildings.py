"""
A site as buildings and storeys, read from its location tree.

NetBox has no type on a location and no number on a storey: a root location is read as a
building, the level under it as a storey, and a storey's place in its building comes from the
custom field the `storey_custom_field` setting names. Tested on stand-in objects, because none of
it touches the database.
"""

from types import SimpleNamespace

from django.test import SimpleTestCase, override_settings

from netbox_spatial_lens.buildings import group_floors, storey_level

# The setting of an estate that numbers its storeys in a custom field named "storey".
WITH_STOREY_FIELD = override_settings(PLUGINS_CONFIG={'netbox_spatial_lens': {'storey_custom_field': 'storey'}})
WITHOUT_STOREY_FIELD = override_settings(PLUGINS_CONFIG={'netbox_spatial_lens': {'storey_custom_field': None}})


class StoreyLevelTest(SimpleTestCase):
    """The level of a storey is the number in its custom field, and nothing else."""

    @WITH_STOREY_FIELD
    def test_the_custom_field_gives_the_level(self):
        self.assertEqual(storey_level(location(1, 'Halle', storey=2)), 2.0)
        self.assertEqual(storey_level(location(2, 'Mezzanine', storey=0.5)), 0.5)

    @WITH_STOREY_FIELD
    def test_a_name_gives_no_level(self):
        # Storeys are named differently on every estate, so the plugin reads no name as a level.
        for name in ('EG', '1.OG', '1.UG', 'DG', 'N-1', 'P1', 'rez-de-chaussée', 'Floor 2', '18'):
            with self.subTest(name=name):
                self.assertIsNone(storey_level(location(1, name)))

    @WITH_STOREY_FIELD
    def test_a_value_that_is_not_a_number_gives_no_level(self):
        for value in ('1', True, None):
            with self.subTest(value=value):
                self.assertIsNone(storey_level(location(1, 'EG', storey=value)))

    @WITHOUT_STOREY_FIELD
    def test_without_the_setting_no_field_is_read(self):
        self.assertIsNone(storey_level(location(1, 'EG', storey=0)))


def location(pk, name, parent=None, **custom_fields):
    return SimpleNamespace(pk=pk, name=name, parent_id=parent.pk if parent else None, custom_field_data=custom_fields)


def floor(pk, name, site=None, location=None):
    return SimpleNamespace(
        pk=pk,
        name=name,
        site_id=site,
        location_id=location.pk if location else None,
        location=location,
    )


@WITH_STOREY_FIELD
class GroupFloorsTest(SimpleTestCase):
    def setUp(self):
        self.tc = location(1, 'Technik Center')
        self.ug = location(2, '1.UG', self.tc, storey=-1)
        self.eg = location(3, 'EG', self.tc, storey=0)
        self.og = location(4, '1.OG', self.tc, storey=1)
        self.zw = location(5, 'ZW', self.tc)
        self.room = location(6, 'TCU1/223 (MDC-TC)', self.ug)
        self.hall = location(7, 'Hauptgebäude')
        self.locations = {loc.pk: loc for loc in (self.tc, self.ug, self.eg, self.og, self.zw, self.room, self.hall)}

    def test_a_floor_bound_to_the_site_is_a_plan_of_the_site(self):
        areal = floor(10, 'ZHFER Areal', site=1)
        index = group_floors([areal], self.locations)
        self.assertEqual(index.plans, [areal])
        self.assertEqual(index.buildings, [])

    def test_a_floor_bound_to_a_building_is_a_plan_of_the_building(self):
        plan = floor(11, 'ZHFER Technik Center', location=self.tc)
        index = group_floors([plan], self.locations)
        (building,) = index.buildings
        self.assertIs(building.location, self.tc)
        self.assertEqual(building.plans, [plan])
        self.assertEqual(building.storeys, [])

    def test_storeys_are_listed_from_the_top_down_and_unknown_ones_last(self):
        floors = [
            floor(20, 'UG', location=self.ug),
            floor(21, 'ZW', location=self.zw),
            floor(22, 'OG', location=self.og),
            floor(23, 'EG', location=self.eg),
        ]
        (building,) = group_floors(floors, self.locations).buildings
        self.assertEqual([storey.location.name for storey in building.storeys], ['1.OG', 'EG', '1.UG', 'ZW'])

    @WITHOUT_STOREY_FIELD
    def test_with_no_levels_the_storeys_are_listed_by_name(self):
        floors = [
            floor(24, 'UG', location=self.ug),
            floor(25, 'ZW', location=self.zw),
            floor(26, 'EG', location=self.eg),
        ]
        (building,) = group_floors(floors, self.locations).buildings
        self.assertEqual([storey.location.name for storey in building.storeys], ['1.UG', 'EG', 'ZW'])

    def test_a_room_is_listed_under_its_storey(self):
        mdc = floor(30, 'MDC', location=self.room)
        (building,) = group_floors([mdc], self.locations).buildings
        (storey,) = building.storeys
        self.assertIs(storey.location, self.ug)
        self.assertEqual(storey.floors, [mdc])

    def test_buildings_are_in_name_order(self):
        floors = [floor(40, 'A', location=self.tc), floor(41, 'B', location=self.hall)]
        names = [building.location.name for building in group_floors(floors, self.locations).buildings]
        self.assertEqual(names, ['Hauptgebäude', 'Technik Center'])

    def test_a_root_location_with_a_level_is_a_storey_of_no_building(self):
        # A small site whose locations are its storeys, with no building above them.
        hall = location(50, 'Hall', storey=0)
        index = group_floors([floor(51, 'Ground floor', location=hall)], {50: hall})
        (building,) = index.buildings
        self.assertIsNone(building.location)
        self.assertIs(building.storeys[0].location, hall)

    def test_a_root_location_named_as_a_storey_is_still_a_building(self):
        eg = location(52, 'EG')
        index = group_floors([floor(53, 'Ground floor', location=eg)], {52: eg})
        (building,) = index.buildings
        self.assertIs(building.location, eg)

    def test_a_floor_whose_building_the_reader_may_not_see_is_still_listed(self):
        # The building is missing from the locations the reader may view, so nothing can name it,
        # but the room the reader may open is not dropped.
        locations = dict(self.locations)
        del locations[self.tc.pk]
        loose = floor(60, 'Hidden building room', location=self.ug)
        index = group_floors([loose], locations)
        self.assertEqual(index.loose, [loose])

    def test_a_floor_whose_own_location_the_reader_may_not_see_is_still_listed(self):
        # Filed under its location, the floor would put that location's name in a heading.
        locations = dict(self.locations)
        del locations[self.tc.pk]
        plan = floor(61, 'Building plan', location=self.tc)
        index = group_floors([plan], locations)
        self.assertEqual(index.loose, [plan])
        self.assertEqual(index.buildings, [])

    def test_a_level_between_two_storeys_puts_the_storey_between_them(self):
        mezzanine = location(70, 'ZW', self.tc, storey=0.5)
        locations = {**self.locations, 70: mezzanine}
        floors = [
            floor(71, 'M', location=mezzanine),
            floor(72, 'E', location=self.eg),
            floor(73, 'O', location=self.og),
        ]
        (building,) = group_floors(floors, locations).buildings
        self.assertEqual([storey.location.name for storey in building.storeys], ['1.OG', 'ZW', 'EG'])
