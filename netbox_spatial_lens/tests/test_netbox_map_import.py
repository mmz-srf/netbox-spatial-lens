"""
Reading netbox-map's plans: which floor each one is, and where its tiles are in centimetres.

Tested on stand-ins rather than netbox-map's own models, so the rules hold whether or not the
plugin is installed.
"""

from types import SimpleNamespace

from django.test import SimpleTestCase

from netbox_spatial_lens.integrations.netbox_map import match_floor, tile_centre, tile_outline


def plan(name='Plan', site=1, location=None, grid=(100, 50)):
    return SimpleNamespace(name=name, site_id=site, location_id=location, grid_width=grid[0], grid_height=grid[1])


def floor(pk, name, site=None, location=None, width=1000.0, depth=500.0):
    return SimpleNamespace(pk=pk, name=name, site_id=site, location_id=location, width_cm=width, depth_cm=depth)


def tile(x, y, width=1, height=1, orientation=0):
    return SimpleNamespace(x_position=x, y_position=y, width=width, height=height, orientation=orientation)


class MatchFloorTest(SimpleTestCase):
    def test_a_plan_of_a_location_is_the_floor_bound_to_it(self):
        floors = [floor(1, 'Other', location=7), floor(2, 'Technik Center 1.UG', location=8)]
        self.assertEqual(match_floor(plan(location=8), floors).pk, 2)

    def test_among_several_floors_of_a_location_the_one_of_the_same_name_wins(self):
        floors = [floor(1, 'A', location=8), floor(2, 'ZHFER Technik Center', location=8)]
        self.assertEqual(match_floor(plan('ZHFER Technik Center', location=8), floors).pk, 2)

    def test_several_floors_and_none_of_the_name_is_no_match(self):
        floors = [floor(1, 'A', location=8), floor(2, 'B', location=8)]
        self.assertIsNone(match_floor(plan('C', location=8), floors))

    def test_a_plan_of_a_site_is_the_one_floor_bound_to_the_site(self):
        floors = [floor(1, 'ZHFER Areal', site=1), floor(2, 'Room', location=8)]
        self.assertEqual(match_floor(plan('Site plan', site=1), floors).pk, 1)

    def test_a_plan_with_no_floor_is_no_match(self):
        self.assertIsNone(match_floor(plan(location=9), [floor(1, 'A', location=8)]))


class TileGeometryTest(SimpleTestCase):
    def setUp(self):
        # 100 x 50 cells on a floor of 1000 x 500 cm: ten centimetres a cell.
        self.plan = plan(grid=(100, 50))
        self.floor = floor(1, 'F')

    def test_a_tile_is_a_rectangle_in_centimetres(self):
        self.assertEqual(
            tile_outline(tile(10, 20, 10, 2), self.plan, self.floor),
            [[100.0, 200.0], [200.0, 200.0], [200.0, 220.0], [100.0, 220.0]],
        )

    def test_a_tile_over_the_edge_is_kept_on_the_floor(self):
        outline = tile_outline(tile(95, 49, 10, 2), self.plan, self.floor)
        self.assertEqual(max(x for x, _ in outline), 1000.0)
        self.assertEqual(max(y for _, y in outline), 500.0)

    def test_a_tile_has_its_centre_and_its_turn(self):
        self.assertEqual(tile_centre(tile(10, 20, 2, 2, orientation=90), self.plan, self.floor), (110.0, 210.0, 90.0))


class CommandTest(SimpleTestCase):
    def test_without_netbox_map_there_is_nothing_to_read(self):
        from django.apps import apps
        from django.core.management import CommandError, call_command

        if apps.is_installed('netbox_map'):
            self.skipTest('netbox-map is installed here')
        with self.assertRaises(CommandError):
            call_command('lens_import_netbox_map')
