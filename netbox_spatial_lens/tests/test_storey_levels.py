"""
The level of a storey: where it stands in its building, kept once in each building.

The site page lists a building's storeys from the top down by it. Two storeys of one building on
the same level would leave their order to their names, so the plugin refuses the second, in the
forms, the API and the database alike, and refuses a move of a location that would bring two
together.
"""

from decimal import Decimal

from dcim.models import Location, Site
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.urls import reverse
from utilities.exceptions import AbortRequest
from utilities.testing import create_test_user

from netbox_spatial_lens.models import StoreyLevel
from netbox_spatial_lens.tests.base import LensTestCase


class StoreyTestCase(LensTestCase):
    """Two buildings with a ground floor each, a storey above one of them and a room on it."""

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.building = Location.objects.create(site=cls.site, name='Technik Center', slug='tc')
        cls.ground = Location.objects.create(site=cls.site, name='EG', slug='eg', parent=cls.building)
        cls.upper = Location.objects.create(site=cls.site, name='1.OG', slug='og1', parent=cls.building)
        cls.room = Location.objects.create(site=cls.site, name='MDC', slug='mdc', parent=cls.ground)
        cls.other = Location.objects.create(site=cls.site, name='Hauptgebäude', slug='hg')
        cls.other_ground = Location.objects.create(site=cls.site, name='EG', slug='hg-eg', parent=cls.other)
        cls.elsewhere = Site.objects.create(name='Elsewhere', slug='elsewhere')


class StoreyLevelRulesTest(StoreyTestCase):
    def test_a_storey_takes_a_level(self):
        StoreyLevel(location=self.ground, level=0).full_clean()

    def test_a_level_is_kept_once_in_a_building(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        with self.assertRaises(ValidationError) as caught:
            StoreyLevel(location=self.upper, level=0).full_clean()
        # The message names the storey that holds the level already.
        self.assertIn('EG', str(caught.exception.error_dict['level']))

    def test_two_buildings_may_share_a_level(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        StoreyLevel(location=self.other_ground, level=0).full_clean()

    def test_a_storey_has_one_level(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        with self.assertRaises(ValidationError):
            StoreyLevel(location=self.ground, level=1).full_clean()

    def test_a_level_is_between_minus_100_and_100(self):
        for level in (-100, Decimal('0.5'), 100):
            with self.subTest(level=level):
                StoreyLevel(location=self.ground, level=level).full_clean()
        for level in (Decimal('-100.01'), 101):
            with self.subTest(level=level), self.assertRaises(ValidationError) as caught:
                StoreyLevel(location=self.ground, level=level).full_clean()
            self.assertIn('level', caught.exception.error_dict)

    def test_a_room_takes_no_level(self):
        with self.assertRaises(ValidationError) as caught:
            StoreyLevel(location=self.room, level=1).full_clean()
        self.assertIn('location', caught.exception.error_dict)

    def test_a_building_whose_storeys_have_levels_takes_none(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        with self.assertRaises(ValidationError) as caught:
            StoreyLevel(location=self.building, level=0).full_clean()
        self.assertIn('location', caught.exception.error_dict)

    def test_a_location_under_a_storey_at_the_top_of_its_site_takes_no_level(self):
        # A small site that files its storeys at the top: what is under a storey is a room.
        hall = Location.objects.create(site=self.elsewhere, name='Hall', slug='hall')
        corner = Location.objects.create(site=self.elsewhere, name='Corner', slug='corner', parent=hall)
        StoreyLevel.objects.create(location=hall, level=0)
        with self.assertRaises(ValidationError) as caught:
            StoreyLevel(location=corner, level=1).full_clean()
        self.assertIn('location', caught.exception.error_dict)

    def test_the_storeys_at_the_top_of_a_site_are_kept_once_in_the_site(self):
        hall = Location.objects.create(site=self.elsewhere, name='Hall', slug='hall')
        annex = Location.objects.create(site=self.elsewhere, name='Annex', slug='annex')
        StoreyLevel.objects.create(location=hall, level=0)
        with self.assertRaises(ValidationError):
            StoreyLevel(location=annex, level=0).full_clean()
        StoreyLevel(location=annex, level=1).full_clean()

    def test_the_building_and_the_site_are_read_from_the_location(self):
        level = StoreyLevel.objects.create(location=self.ground, level=0)
        self.assertEqual((level.building, level.site), (self.building, self.site))
        hall = Location.objects.create(site=self.elsewhere, name='Hall', slug='hall')
        level = StoreyLevel.objects.create(location=hall, level=0)
        self.assertEqual((level.building, level.site), (None, self.elsewhere))

    def test_the_database_keeps_a_level_once_in_a_building(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            StoreyLevel.objects.create(location=self.upper, level=0)

    def test_the_database_keeps_a_level_once_among_the_storeys_at_the_top_of_a_site(self):
        hall = Location.objects.create(site=self.elsewhere, name='Hall', slug='hall')
        annex = Location.objects.create(site=self.elsewhere, name='Annex', slug='annex')
        StoreyLevel.objects.create(location=hall, level=0)
        with self.assertRaises(IntegrityError), transaction.atomic():
            StoreyLevel.objects.create(location=annex, level=0)


class MovingALocationTest(StoreyTestCase):
    """
    A level holds within one building, so a location whose level it would carry elsewhere stays.
    """

    def test_a_storey_with_a_level_does_not_move_to_another_building(self):
        StoreyLevel.objects.create(location=self.upper, level=1)
        self.upper.parent = self.other
        with self.assertRaises(AbortRequest):
            self.upper.save()

    def test_a_building_whose_storeys_have_levels_does_not_move_under_another_location(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        self.building.parent = self.other
        with self.assertRaises(AbortRequest):
            self.building.save()

    def test_a_storey_at_the_top_of_its_site_does_not_move_to_another_site(self):
        hall = Location.objects.create(site=self.elsewhere, name='Hall', slug='hall')
        StoreyLevel.objects.create(location=hall, level=0)
        hall.site = self.site
        with self.assertRaises(AbortRequest):
            hall.save()

    def test_a_building_whose_storeys_have_levels_does_not_move_to_another_site(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        self.other.site = self.elsewhere
        self.other.save()
        self.building.site = self.elsewhere
        with self.assertRaises(AbortRequest):
            self.building.save()

    def test_a_storey_with_a_level_is_still_renamed(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        self.ground.name = 'Erdgeschoss'
        self.ground.save()

    def test_a_location_with_no_level_moves_freely(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        self.room.parent = self.upper
        self.room.save()

    def test_the_api_says_why_a_move_is_refused(self):
        user = create_test_user()
        user.is_superuser = True
        user.save()
        self.client.force_login(user)
        StoreyLevel.objects.create(location=self.upper, level=1)
        response = self.client.patch(
            reverse('dcim-api:location-detail', args=[self.upper.pk]),
            {'parent': self.other.pk},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn('storey level', response.content.decode())


class StoreyLevelPagesTest(StoreyTestCase):
    def setUp(self):
        self.user = create_test_user()
        self.user.is_superuser = True
        self.user.save()
        self.client.force_login(self.user)

    def test_a_level_is_written_through_the_api(self):
        response = self.client.post(
            reverse('plugins-api:netbox_spatial_lens-api:storeylevel-list'),
            {'location': self.ground.pk, 'level': '0.5'},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(response.json()['building']['id'], self.building.pk)

    def test_the_api_refuses_a_second_level_in_a_building(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        response = self.client.post(
            reverse('plugins-api:netbox_spatial_lens-api:storeylevel-list'),
            {'location': self.upper.pk, 'level': 0},
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400, response.content)

    def test_the_list_names_the_building_of_each_storey(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        response = self.client.get(reverse('plugins:netbox_spatial_lens:storeylevel_list'))
        self.assertContains(response, 'Technik Center')

    def test_the_list_offers_no_bulk_edit(self):
        # A level is kept once in a building, so no value is worth setting across several.
        StoreyLevel.objects.create(location=self.ground, level=0)
        response = self.client.get(reverse('plugins:netbox_spatial_lens:storeylevel_list'))
        self.assertContains(response, 'storey-levels/delete/')
        self.assertNotContains(response, 'storey-levels/edit/')

    def test_the_form_refuses_a_second_level_in_a_building(self):
        StoreyLevel.objects.create(location=self.ground, level=0)
        response = self.client.post(
            reverse('plugins:netbox_spatial_lens:storeylevel_add'), {'location': self.upper.pk, 'level': 0}
        )
        self.assertEqual(response.status_code, 200)
        self.assertFalse(StoreyLevel.objects.filter(location=self.upper).exists())

    def test_levels_are_imported_by_the_id_of_the_location(self):
        # By id: a storey is named "EG" in every building of a site, so a name does not say which.
        response = self.client.post(
            reverse('plugins:netbox_spatial_lens:storeylevel_bulk_import'),
            {
                'data': f'location,level\n{self.ground.pk},0\n{self.upper.pk},1\n',
                'format': 'csv',
                'csv_delimiter': 'auto',
            },
        )
        self.assertEqual(response.status_code, 302, response.content[:3000])
        self.assertEqual(
            dict(StoreyLevel.objects.values_list('location__name', 'level')), {'EG': Decimal(0), '1.OG': Decimal(1)}
        )
