"""
Where a port sits on the face of its device: the stored rectangles, their rules, and the cable
in the rack view that leaves from them.
"""

import json

from dcim.models import (
    Device,
    Interface,
    InterfaceTemplate,
    Module,
    ModuleBay,
    ModuleBayTemplate,
    ModuleType,
    RearPortTemplate,
)
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase
from django.urls import reverse
from extras.models import ImageAttachment
from utilities.api import get_serializer_for_model

from netbox_spatial_lens.elevation import build_elevation
from netbox_spatial_lens.faceplate.api import FaceLayoutSerializer
from netbox_spatial_lens.faceplate.geometry import Layouts, ModuleSlot, PortRect, place_of, validate_ports
from netbox_spatial_lens.faceplate.models import FaceLayout, layouts_for, modules_for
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


LAYOUTS = Layouts(
    device_types={
        (7, 'front'): {('interfaces', 'eth0'): PortRect(0.1, 0.2, 0.05, 0.3)},
        (7, 'rear'): {('power-ports', 'psu0'): PortRect(0.8, 0.2, 0.1, 0.5)},
    }
)


class PlaceOfTest(SimpleTestCase):
    layouts = LAYOUTS

    def test_a_port_is_found_on_the_face_it_was_placed_on(self):
        self.assertEqual(place_of(self.layouts, {}, 7, 'dcim.interface', 'eth0').face, 'front')
        self.assertEqual(place_of(self.layouts, {}, 7, 'dcim.powerport', 'psu0').face, 'rear')

    def test_a_port_with_no_place_is_none(self):
        self.assertIsNone(place_of(self.layouts, {}, 7, 'dcim.interface', 'eth9'))
        self.assertIsNone(place_of(self.layouts, {}, 8, 'dcim.interface', 'eth0'))
        self.assertIsNone(place_of(self.layouts, {}, 7, 'circuits.circuittermination', 'eth0'))


# A chassis (device type 7) with a linecard (module type 20) in its bay 3, and an SFP (module type 30)
# in the linecard's bay for port 1. Module 101 is the linecard, 102 the SFP.
BAY = PortRect(0.04, 0.2, 0.92, 0.08)
SFP_CAGE = PortRect(0.05, 0.25, 0.05, 0.5)
LINECARD_PORT = PortRect(0.5, 0.25, 0.05, 0.5)
MODULE_LAYOUTS = Layouts(
    device_types={
        (7, 'front'): {('module-bays', '3'): BAY, ('interfaces', 'Ethernet3/9'): PortRect(0.9, 0.9, 0.05, 0.05)},
    },
    module_types={
        (20, 'front'): {
            ('module-bays', 'SFP {module}/1'): SFP_CAGE,
            ('interfaces', 'Ethernet{module}/2'): LINECARD_PORT,
            ('interfaces', 'Ethernet{module}/9'): LINECARD_PORT,
        },
        (30, 'front'): {},
        # A front-to-back cassette: LC on its front, a rear port on its back.
        (40, 'front'): {('front-ports', '{module}/1'): LINECARD_PORT},
        (40, 'rear'): {('rear-ports', '{module}/R1'): LINECARD_PORT},
    },
)
MODULES = {
    101: ModuleSlot(module_type_id=20, bay_name='3', bay_position='3', parent_id=None),
    102: ModuleSlot(module_type_id=30, bay_name='SFP 3/1', bay_position='1', parent_id=101),
    103: ModuleSlot(module_type_id=40, bay_name='3', bay_position='3', parent_id=None),
}
# The bay seen from behind the device: the same place, its x running the other way.
BAY_FROM_BEHIND = PortRect(1 - BAY.x - BAY.w, BAY.y, BAY.w, BAY.h)


class ModulePlaceTest(SimpleTestCase):
    """A port on a module is placed through the bays it sits in, as deep as they go."""

    def test_a_rectangle_inside_another_is_scaled_into_it(self):
        inner = PortRect(0.5, 0.5, 0.5, 0.5).within(PortRect(0.2, 0.4, 0.4, 0.2))
        for got, expected in zip((inner.x, inner.y, inner.w, inner.h), (0.4, 0.5, 0.2, 0.1), strict=True):
            self.assertAlmostEqual(got, expected)

    def test_a_port_of_a_module_type_lands_inside_its_bay(self):
        found = place_of(MODULE_LAYOUTS, MODULES, 7, 'dcim.interface', 'Ethernet3/2', module_id=101)
        self.assertEqual(found.face, 'front')
        self.assertEqual(found.rect, LINECARD_PORT.within(BAY))

    def test_a_module_with_no_layout_spreads_its_ports_over_its_bay(self):
        # The SFP's type places nothing, so its port takes the cage the linecard gives it.
        found = place_of(MODULE_LAYOUTS, MODULES, 7, 'dcim.interface', 'Ethernet3/1/1', module_id=102)
        self.assertIsNone(found.rect)
        self.assertEqual(found.module_id, 102)
        self.assertEqual(found.frame, SFP_CAGE.within(BAY))

    def test_the_device_types_own_entry_wins(self):
        found = place_of(MODULE_LAYOUTS, MODULES, 7, 'dcim.interface', 'Ethernet3/9', module_id=101)
        self.assertEqual(found.rect, PortRect(0.9, 0.9, 0.05, 0.05))

    def test_a_bay_with_no_rectangle_places_nothing(self):
        modules = {**MODULES, 101: ModuleSlot(module_type_id=20, bay_name='4', bay_position='4', parent_id=None)}
        self.assertIsNone(place_of(MODULE_LAYOUTS, modules, 7, 'dcim.interface', 'Ethernet4/2', module_id=101))

    def test_a_name_with_a_token_per_level_resolves_level_by_level(self):
        layouts = Layouts(
            device_types=MODULE_LAYOUTS.device_types,
            module_types={
                **MODULE_LAYOUTS.module_types,
                (30, 'front'): {('interfaces', 'Ethernet{module}/{module}'): LINECARD_PORT},
            },
        )
        found = place_of(layouts, MODULES, 7, 'dcim.interface', 'Ethernet3/1', module_id=102)
        self.assertEqual(found.rect, LINECARD_PORT.within(SFP_CAGE.within(BAY)))

    def test_a_module_that_is_its_own_parent_does_not_loop(self):
        modules = {101: ModuleSlot(module_type_id=20, bay_name='x', bay_position='1', parent_id=101)}
        self.assertIsNone(place_of(MODULE_LAYOUTS, modules, 7, 'dcim.interface', 'Ethernet1/2', module_id=101))

    def test_the_back_of_a_module_is_on_the_back_of_the_device_behind_its_bay(self):
        found = place_of(MODULE_LAYOUTS, MODULES, 7, 'dcim.rearport', '3/R1', module_id=103)
        self.assertEqual(found.face, 'rear')
        self.assertEqual(found.rect, LINECARD_PORT.within(BAY_FROM_BEHIND))
        self.assertEqual(place_of(MODULE_LAYOUTS, MODULES, 7, 'dcim.frontport', '3/1', module_id=103).face, 'front')

    def test_a_rear_port_with_no_place_is_spread_behind_the_bay(self):
        # Its cable runs to the back of the rack, so it must not leave from the front of the bay.
        found = place_of(MODULE_LAYOUTS, MODULES, 7, 'dcim.rearport', '3/R2', module_id=103)
        self.assertEqual((found.face, found.rect, found.frame), ('rear', None, BAY_FROM_BEHIND))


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
        return build_scene(elevation, layouts=layouts_for(types, (), FaceLayout.objects.all()))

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
            layouts_for(types, (), FaceLayout.objects.all())


class ModuleSceneTest(LensTestCase):
    """A cable plugged into a port on a module leaves from the port, through the bay it sits in."""

    def setUp(self):
        self.rack = make_rack(self.site, u_height=12)
        self.chassis = make_device(
            self.site, self.rack, 'chassis', self.role, self.manufacturer, position=1, u_height=4
        )
        self.peer = make_device(self.site, self.rack, 'peer', self.role, self.manufacturer, position=8, interfaces=2)
        self.linecard_type = ModuleType.objects.create(manufacturer=self.manufacturer, model='LC-36')
        bay = ModuleBay.objects.create(device=self.chassis, name='3', position='3')
        self.linecard = Module.objects.create(device=self.chassis, module_bay=bay, module_type=self.linecard_type)
        self.ports = [
            Interface.objects.create(
                device=self.chassis, module=self.linecard, name=f'Ethernet3/{n}', type='10gbase-x-sfpp'
            )
            for n in (1, 2)
        ]
        self.links = [cable(p, self.peer.interfaces.get(name=f'eth{i}')) for i, p in enumerate(self.ports)]
        FaceLayout.objects.create(
            device_type=self.chassis.device_type,
            face='front',
            ports=[port('3', x=0.0, y=0.5, w=1.0, h=0.25, kind='module-bays')],
        )

    def _scene(self):
        elevation = build_elevation(self.rack)
        modules = modules_for({m.device.pk for m in elevation.devices}, Module.objects.all())
        layouts = layouts_for(
            {m.device.device_type_id for m in elevation.devices},
            {slot.module_type_id for slot in modules.values()},
            FaceLayout.objects.all(),
        )
        return build_scene(elevation, layouts=layouts, modules=modules)

    def _start(self, scene, link):
        routed = next(c for c in scene.cables if c.run.cable.pk == link.pk)
        return routed.points[0] if routed.run.local_device.pk == self.chassis.pk else routed.points[-1]

    def _box(self, scene):
        return next(d.box for d in scene.devices if d.device.pk == self.chassis.pk)

    def test_a_port_placed_on_its_module_type_is_placed_inside_the_bay(self):
        FaceLayout.objects.create(
            module_type=self.linecard_type, face='front', ports=[port('Ethernet{module}/2', x=0.5, y=0.0, w=0.5, h=1.0)]
        )
        scene = self._scene()
        box = self._box(scene)
        x, y, z = self._start(scene, self.links[1])
        # The port is the right half of the bay, and the bay the third quarter of the face from the top.
        self.assertAlmostEqual(x, box.x - box.w / 2 + 0.75 * box.w)
        self.assertAlmostEqual(y, box.y + box.h / 2 - 0.625 * box.h)
        self.assertAlmostEqual(z, box.front_z)

    def test_a_module_with_no_layout_spreads_its_ports_across_its_bay(self):
        scene = self._scene()
        box = self._box(scene)
        first, second = (self._start(scene, link) for link in self.links)
        self.assertAlmostEqual(first[0], box.x - box.w / 2 + 0.25 * box.w)
        self.assertAlmostEqual(second[0], box.x - box.w / 2 + 0.75 * box.w)
        self.assertAlmostEqual(first[1], box.y + box.h / 2 - 0.625 * box.h)

    def test_the_modules_of_a_rack_are_one_query(self):
        with self.assertNumQueries(1):
            modules_for({self.chassis.pk, self.peer.pk}, Module.objects.all())


class FaceLayoutModelTest(LensTestCase):
    def setUp(self):
        self.device = make_device(self.site, make_rack(self.site), 'srv', self.role, self.manufacturer, interfaces=1)
        self.module_type = ModuleType.objects.create(manufacturer=self.manufacturer, model='LC')

    def test_clean_refuses_a_bad_rectangle(self):
        layout = FaceLayout(device_type=self.device.device_type, face='front', ports=[port('eth0', x=2)])
        with self.assertRaises(ValidationError):
            layout.full_clean()

    def test_a_layout_belongs_to_a_device_type_or_a_module_type_not_both(self):
        both = FaceLayout(device_type=self.device.device_type, module_type=self.module_type, face='front')
        neither = FaceLayout(face='front')
        for layout in (both, neither):
            with self.subTest(layout=layout.device_type_id), self.assertRaises(ValidationError) as refused:
                layout.full_clean()
            # One clear message, not the database's own words for the constraint beside it.
            messages = [m for ms in refused.exception.message_dict.values() for m in ms]
            self.assertEqual(len(messages), 1, messages)
            self.assertIn('to one only', messages[0])

    def test_a_module_types_back_holds_ports_but_no_bays(self):
        # A front-to-back cassette has ports on its back; a module is only ever put in from the front.
        RearPortTemplate.objects.create(module_type=self.module_type, name='{module}/R1', type='lc')
        ModuleBayTemplate.objects.create(module_type=self.module_type, name='{module}/01', position='1')
        FaceLayout(
            module_type=self.module_type, face='rear', ports=[port('{module}/R1', kind='rear-ports')]
        ).full_clean()
        with self.assertRaises(ValidationError):
            FaceLayout(
                module_type=self.module_type, face='rear', ports=[port('{module}/01', kind='module-bays')]
            ).full_clean()

    def test_a_name_with_no_template_is_refused(self):
        # A typo in a name would otherwise be stored and never place anything.
        InterfaceTemplate.objects.create(module_type=self.module_type, name='Ethernet{module}/1', type='10gbase-x-sfpp')
        ModuleBayTemplate.objects.create(module_type=self.module_type, name='{module}/01', position='1')
        layout = FaceLayout(
            module_type=self.module_type,
            face='front',
            ports=[
                port('Ethernet{module}/1'),
                port('{module}/01', kind='module-bays'),
                port('{module}/99', kind='module-bays'),
            ],
        )
        with self.assertRaises(ValidationError) as refused:
            layout.full_clean()
        (message,) = refused.exception.message_dict['ports']
        self.assertIn('{module}/99', message)
        self.assertNotIn('{module}/01', message)

    def test_a_device_type_may_name_a_port_its_devices_have(self):
        # The finished name of a port on a module, as a device of the type has it, wins over the module's layout.
        FaceLayout(device_type=self.device.device_type, face='front', ports=[port('eth0')]).full_clean()
        with self.assertRaises(ValidationError):
            FaceLayout(device_type=self.device.device_type, face='front', ports=[port('eth9')]).full_clean()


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

    def test_a_module_type_has_a_tab_of_its_own(self):
        module_type = ModuleType.objects.create(manufacturer=self.manufacturer, model='LC-8')
        InterfaceTemplate.objects.create(module_type=module_type, name='Ethernet{module}/1', type='10gbase-x-sfpp')
        ModuleBayTemplate.objects.create(module_type=module_type, name='SFP {module}/1', position='1')
        response = self.client.get(reverse('dcim:moduletype_lens_faces', args=[module_type.pk]))
        self.assertEqual(response.status_code, 200)
        config = response.context['faceplate_config']
        # Named as the templates are, token and all: one layout serves the module in any bay.
        self.assertEqual(config['templates']['interfaces'], ['Ethernet{module}/1'])
        self.assertEqual(config['templates']['module-bays'], ['SFP {module}/1'])
        self.assertEqual(config['faces'], ['front', 'rear'])
        self.assertEqual(config['owner'], {'field': 'module_type', 'id': module_type.pk})

    def test_a_module_type_is_drawn_over_its_image_attachments(self):
        # NetBox gives a module type no image field, so its pictures are image attachments.
        module_type = ModuleType.objects.create(manufacturer=self.manufacturer, model='LC-36')
        InterfaceTemplate.objects.create(module_type=module_type, name='Ethernet{module}/1', type='10gbase-x-sfpp')
        object_type = ContentType.objects.get_for_model(ModuleType)
        ImageAttachment.objects.bulk_create(
            [
                ImageAttachment(
                    object_type=object_type,
                    object_id=module_type.pk,
                    name='LC rear',
                    image='image-attachments/lc-rear.png',
                    image_width=100,
                    image_height=50,
                ),
                ImageAttachment(
                    object_type=object_type,
                    object_id=module_type.pk,
                    name='LC front',
                    image='image-attachments/lc-front.png',
                    image_width=160,
                    image_height=16,
                ),
            ]
        )
        url = reverse('dcim:moduletype_lens_faces', args=[module_type.pk])
        config = self.client.get(url).context['faceplate_config']
        self.assertTrue(config['images']['front'].endswith('image-attachments/lc-front.png'))
        self.assertTrue(config['images']['rear'].endswith('image-attachments/lc-rear.png'))
        # Drawn at the proportions of its front image, unless the reader picks others.
        self.assertAlmostEqual(config['face']['width'] / config['face']['height'], 10.0)
        config = self.client.get(f'{url}?aspect=4').context['faceplate_config']
        self.assertAlmostEqual(config['face']['width'] / config['face']['height'], 4.0)

    def test_the_device_types_bays_can_be_placed(self):
        ModuleBayTemplate.objects.create(device_type=self.device.device_type, name='3', position='3')
        response = self.client.get(reverse('dcim:devicetype_lens_faces', args=[self.device.device_type.pk]))
        self.assertEqual(response.context['faceplate_config']['templates']['module-bays'], ['3'])

    def test_the_api_stores_a_module_type_layout(self):
        module_type = ModuleType.objects.create(manufacturer=self.manufacturer, model='LC-8')
        InterfaceTemplate.objects.create(module_type=module_type, name='Ethernet{module}/1', type='10gbase-x-sfpp')
        response = self.client.post(
            reverse('plugins-api:netbox_spatial_lens-api:facelayout-list'),
            data=json.dumps({'module_type': module_type.pk, 'face': 'front', 'ports': [port('Ethernet{module}/1')]}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(FaceLayout.objects.get(module_type=module_type).ports[0]['name'], 'Ethernet{module}/1')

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
