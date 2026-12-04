"""
Where a port sits on the face of its device: the stored rectangles, their rules, and the cable
in the rack view that leaves from them.
"""

import json

from dcim.models import Device, InterfaceTemplate
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.urls import reverse
from utilities.api import get_serializer_for_model

from netbox_spatial_lens.elevation import build_elevation
from netbox_spatial_lens.faceplate.api import FaceLayoutSerializer
from netbox_spatial_lens.faceplate.geometry import PortRect, place_of, validate_ports
from netbox_spatial_lens.faceplate.models import FaceLayout, layouts_for
from netbox_spatial_lens.scene import FRONT, REAR, Box, build_scene, face_point
from netbox_spatial_lens.tests.base import LensTestCase, cable, make_device, make_rack
from netbox_spatial_lens.tests.test_views import ViewTestCase, grant


def port(name, x=0.1, y=0.2, w=0.05, h=0.3, kind='interfaces'):
    return {'kind': kind, 'name': name, 'x': x, 'y': y, 'w': w, 'h': h}


class PortRulesTest(SimpleTestCase):
    """The one function that decides whether a list of port rectangles may be stored."""

    def test_a_list_of_rectangles_inside_the_face_is_accepted(self):
        validate_ports([port('eth0'), port('eth1', x=0.2), port('psu0', kind='power-ports')])

    def test_an_empty_face_is_accepted(self):
        validate_ports([])

    def test_it_must_be_a_list(self):
        with self.assertRaises(ValidationError):
            validate_ports({'eth0': port('eth0')})

    def test_an_unknown_kind_is_refused(self):
        with self.assertRaises(ValidationError):
            validate_ports([port('fan0', kind='fans')])

    def test_a_rectangle_past_the_edge_is_refused(self):
        for bad in (port('a', x=-0.01), port('a', x=0.97, w=0.05), port('a', y=0.8, h=0.3), port('a', w=0)):
            with self.subTest(port=bad), self.assertRaises(ValidationError):
                validate_ports([bad])

    def test_a_port_named_twice_is_refused(self):
        with self.assertRaises(ValidationError):
            validate_ports([port('eth0'), port('eth0', x=0.5)])

    def test_the_same_name_in_two_kinds_is_two_ports(self):
        # A patch panel's front port 1 and rear port 1 share a name and are different ports.
        validate_ports([port('1', kind='front-ports'), port('1', kind='rear-ports')])

    def test_a_missing_value_is_refused(self):
        entry = port('eth0')
        del entry['h']
        with self.assertRaises(ValidationError):
            validate_ports([entry])

    def test_a_number_given_as_text_is_refused(self):
        with self.assertRaises(ValidationError):
            validate_ports([port('eth0', x='0.1')])

    def test_every_bad_port_is_named_at_once(self):
        # A layout of 228 ports refused one port at a time takes 228 round trips to fix.
        with self.assertRaises(ValidationError) as refused:
            validate_ports([port('eth0', kind='fans'), port('eth1'), port('eth2', x=2)])
        messages = refused.exception.message_dict['ports']
        self.assertEqual(len(messages), 2)
        self.assertIn('eth0', messages[0])
        self.assertIn('eth2', messages[1])

    def test_an_unknown_kind_names_the_kinds_there_are(self):
        with self.assertRaises(ValidationError) as refused:
            validate_ports([port('fan0', kind='fans')])
        self.assertIn('interfaces', refused.exception.message_dict['ports'][0])
        self.assertIn('power-outlets', refused.exception.message_dict['ports'][0])


class FaceLayoutSerializerLookupTest(SimpleTestCase):
    def test_netbox_finds_the_serializer_by_the_model(self):
        # NetBox looks a model's serializer up in `<app>.api.serializers`, and a delete needs it.
        self.assertIs(get_serializer_for_model(FaceLayout), FaceLayoutSerializer)


class FacePointTest(SimpleTestCase):
    """A stored rectangle turned into the point on the 3D box a cable leaves from."""

    box = Box(x=0.0, y=500.0, z=0.0, w=480.0, h=40.0, d=600.0)

    def test_the_middle_of_the_face_is_the_middle_of_the_box(self):
        x, y, z = face_point(self.box, FRONT, PortRect(0.45, 0.4, 0.1, 0.2))
        self.assertAlmostEqual(x, 0.0)
        self.assertAlmostEqual(y, 500.0)
        self.assertAlmostEqual(z, self.box.front_z)

    def test_the_left_of_the_front_is_to_the_left_and_the_top_is_up(self):
        x, y, _ = face_point(self.box, FRONT, PortRect(0.0, 0.0, 0.1, 0.5))
        self.assertAlmostEqual(x, -240.0 + 24.0)
        self.assertAlmostEqual(y, 500.0 + 20.0 - 10.0)

    def test_the_left_of_the_rear_is_the_other_way_round(self):
        # Seen from behind the cabinet, the left of the face is towards +x.
        x, _, z = face_point(self.box, REAR, PortRect(0.0, 0.0, 0.1, 0.5))
        self.assertAlmostEqual(x, 240.0 - 24.0)
        self.assertAlmostEqual(z, self.box.rear_z)


LAYOUTS = {
    (7, 'front'): {('interfaces', 'eth0'): PortRect(0.1, 0.2, 0.05, 0.3)},
    (7, 'rear'): {('power-ports', 'psu0'): PortRect(0.8, 0.2, 0.1, 0.5)},
}


class PlaceOfTest(SimpleTestCase):
    layouts = LAYOUTS

    def test_a_port_is_found_on_the_face_it_was_placed_on(self):
        self.assertEqual(place_of(self.layouts, 7, 'dcim.interface', 'eth0')[0], 'front')
        self.assertEqual(place_of(self.layouts, 7, 'dcim.powerport', 'psu0')[0], 'rear')

    def test_a_port_with_no_place_is_none(self):
        self.assertIsNone(place_of(self.layouts, 7, 'dcim.interface', 'eth9'))
        self.assertIsNone(place_of(self.layouts, 8, 'dcim.interface', 'eth0'))
        self.assertIsNone(place_of(self.layouts, 7, 'circuits.circuittermination', 'eth0'))


class StoredPositionSceneTest(LensTestCase):
    """The rack view's cables leave from the stored port, on the stored face."""

    def setUp(self):
        self.rack = make_rack(self.site, u_height=12)
        self.server = make_device(self.site, self.rack, 'srv', self.role, self.manufacturer, position=1, interfaces=2)
        self.peer = make_device(self.site, self.rack, 'peer', self.role, self.manufacturer, position=6, interfaces=2)
        self.link = cable(self.server.interfaces.get(name='eth0'), self.peer.interfaces.get(name='eth0'))
        self.other = cable(self.server.interfaces.get(name='eth1'), self.peer.interfaces.get(name='eth1'))

    def _scene(self):
        elevation = build_elevation(self.rack)
        types = {m.device.device_type_id for m in elevation.devices}
        return build_scene(elevation, layouts=layouts_for(types, FaceLayout.objects.all()))

    def _start(self, scene, link):
        routed = next(c for c in scene.cables if c.run.cable.pk == link.pk)
        return routed.points[0] if routed.run.local_device.pk == self.server.pk else routed.points[-1]

    def _box(self, scene, device):
        return next(d.box for d in scene.devices if d.device.pk == device.pk)

    def test_a_placed_port_is_where_the_cable_leaves(self):
        FaceLayout.objects.create(
            device_type=self.server.device_type, face='rear', ports=[port('eth0', x=0.0, y=0.0, w=0.1, h=0.5)]
        )
        scene = self._scene()
        box = self._box(scene, self.server)
        x, y, z = self._start(scene, self.link)
        self.assertAlmostEqual(x, box.x + box.w / 2 - 0.05 * box.w)
        self.assertAlmostEqual(y, box.y + box.h / 4)
        self.assertAlmostEqual(z, box.rear_z)

    def test_the_stored_face_wins_over_the_role(self):
        # A server is cabled at its back by its role; its layout puts eth0 on its front.
        FaceLayout.objects.create(device_type=self.server.device_type, face='front', ports=[port('eth0')])
        scene = self._scene()
        self.assertAlmostEqual(self._start(scene, self.link)[2], self._box(scene, self.server).front_z)

    def test_a_device_mounted_on_the_rear_turns_its_layout_round(self):
        self.server.face = 'rear'
        self.server.save()
        FaceLayout.objects.create(device_type=self.server.device_type, face='front', ports=[port('eth0')])
        scene = self._scene()
        self.assertAlmostEqual(self._start(scene, self.link)[2], self._box(scene, self.server).rear_z)

    def test_a_port_with_no_place_is_spread_as_before(self):
        FaceLayout.objects.create(device_type=self.server.device_type, face='rear', ports=[port('eth0')])
        scene = self._scene()
        box = self._box(scene, self.server)
        # eth1 has no place, so it leaves from the middle height of its face like every port did.
        self.assertAlmostEqual(self._start(scene, self.other)[1], box.y)

    def test_without_layouts_nothing_changes(self):
        before = build_scene(build_elevation(self.rack)).as_json()
        self.assertEqual(self._scene().as_json(), before)

    def test_the_layouts_of_a_rack_are_one_query(self):
        types = {self.server.device_type_id, self.peer.device_type_id}
        for device_type_id in types:
            FaceLayout.objects.create(device_type_id=device_type_id, face='front', ports=[port('eth0')])
        with self.assertNumQueries(1):
            layouts_for(types, FaceLayout.objects.all())


class FaceLayoutModelTest(LensTestCase):
    def test_clean_refuses_a_bad_rectangle(self):
        device = make_device(self.site, make_rack(self.site), 'srv', self.role, self.manufacturer)
        layout = FaceLayout(device_type=device.device_type, face='front', ports=[port('eth0', x=2)])
        with self.assertRaises(ValidationError):
            layout.full_clean()


class PortLayoutTabTest(ViewTestCase):
    def setUp(self):
        super().setUp()
        self.device = make_device(self.site, make_rack(self.site), 'sw', self.role, self.manufacturer, u_height=2)
        InterfaceTemplate.objects.create(device_type=self.device.device_type, name='Gi1/0/10', type='1000base-t')
        InterfaceTemplate.objects.create(device_type=self.device.device_type, name='Gi1/0/2', type='1000base-t')

    def test_the_tab_lists_the_ports_in_natural_order(self):
        response = self.client.get(reverse('dcim:devicetype_lens_faces', args=[self.device.device_type.pk]))
        self.assertEqual(response.status_code, 200)
        config = response.context['faceplate_config']
        self.assertEqual(config['templates']['interfaces'], ['Gi1/0/2', 'Gi1/0/10'])
        # The face is drawn at the shape the 3D box has: a 19-inch faceplate, two units tall.
        self.assertAlmostEqual(config['face']['width'], 482.6)
        self.assertAlmostEqual(config['face']['height'], 2 * 44.45)

    def test_the_api_stores_a_layout(self):
        response = self.client.post(
            reverse('plugins-api:netbox_spatial_lens-api:facelayout-list'),
            data=json.dumps({'device_type': self.device.device_type.pk, 'face': 'front', 'ports': [port('Gi1/0/2')]}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(FaceLayout.objects.get(device_type=self.device.device_type).ports[0]['name'], 'Gi1/0/2')

    def test_the_api_refuses_a_rectangle_past_the_edge(self):
        response = self.client.post(
            reverse('plugins-api:netbox_spatial_lens-api:facelayout-list'),
            data=json.dumps(
                {'device_type': self.device.device_type.pk, 'face': 'front', 'ports': [port('Gi1/0/2', x=0.99)]}
            ),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 400)

    def test_the_api_deletes_a_layout(self):
        layout = FaceLayout.objects.create(device_type=self.device.device_type, face='front', ports=[])
        url = reverse('plugins-api:netbox_spatial_lens-api:facelayout-detail', args=[layout.pk])
        response = self.client.delete(url)
        self.assertEqual(response.status_code, 204, response.content)
        self.assertFalse(FaceLayout.objects.filter(pk=layout.pk).exists())


class FaceLayoutVisibilityTest(ViewTestCase):
    def test_a_reader_who_may_not_see_layouts_gets_the_drawing_as_before(self):
        rack = make_rack(self.site, u_height=10)
        server = make_device(self.site, rack, 'srv', self.role, self.manufacturer, position=1, interfaces=1)
        peer = make_device(self.site, rack, 'peer', self.role, self.manufacturer, position=5, interfaces=1)
        cable(server.interfaces.first(), peer.interfaces.first())
        FaceLayout.objects.create(device_type=server.device_type, face='front', ports=[port('eth0')])

        self.user.is_superuser = False
        self.user.save()
        for model in ('dcim.rack', 'dcim.device', 'dcim.interface', 'dcim.cable'):
            grant(self.user, model)
        response = self.client.get(reverse('dcim:rack_lens', args=[rack.pk]))
        scene = response.context['rack3d_config']['scene']
        expected = build_scene(build_elevation(rack, devices_queryset=Device.objects.all())).as_json()
        self.assertEqual(scene['cables'], expected['cables'])
