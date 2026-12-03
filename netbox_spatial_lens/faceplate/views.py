"""
The Port layout tab of a device type: its front and rear images, with a rectangle over each port.
"""

from dcim.models import DeviceType
from django.apps import apps
from django.urls import reverse
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from netbox_spatial_lens.faceplate.geometry import DEFAULT_SIZE_MM, FACE_WIDTH_MM, PORT_KINDS
from netbox_spatial_lens.faceplate.models import FaceLayout
from netbox_spatial_lens.geometry import natural_key
from netbox_spatial_lens.scene import UNIT_MM

__all__ = ('DeviceTypePortLayoutView',)

# What each kind of port is called in the list beside the face.
KIND_LABELS = {
    'interfaces': 'Interfaces',
    'front-ports': 'Front ports',
    'rear-ports': 'Rear ports',
    'console-ports': 'Console ports',
    'console-server-ports': 'Console server ports',
    'power-ports': 'Power ports',
    'power-outlets': 'Power outlets',
}


def template_names(device_type, user) -> dict[str, list[str]]:
    """The names of the device type's port templates the reader may see, by kind, in natural order."""
    names = {}
    for model_name, kind in PORT_KINDS.items():
        model = apps.get_model('dcim', f'{model_name}template')
        rows = model.objects.restrict(user, 'view').filter(device_type=device_type).values_list('name', flat=True)
        names[kind] = sorted(rows, key=natural_key)
    return names


@register_model_view(DeviceType, 'lens_faces', path='port-layout')
class DeviceTypePortLayoutView(generic.ObjectView):
    """
    Where each port sits on the front and the rear of a device type, drawn over its images.

    A tab on NetBox's own device type page, because the layout belongs to the type: every device
    of it is cabled from the same places, and the rack view reads it for all of them.
    """

    queryset = DeviceType.objects.select_related('manufacturer')
    template_name = 'netbox_spatial_lens/device_type_faces.html'
    tab = ViewTab(label='Port layout', permission='netbox_spatial_lens.view_facelayout', weight=2100)

    def get_extra_context(self, request, instance):
        width, height = FACE_WIDTH_MM, float(instance.u_height) * UNIT_MM
        layouts = {
            layout.face: {
                'id': layout.pk,
                'url': reverse('plugins-api:netbox_spatial_lens-api:facelayout-detail', args=[layout.pk]),
                'lastUpdated': layout.last_updated.isoformat() if layout.last_updated else None,
                'ports': layout.ports,
            }
            for layout in FaceLayout.objects.restrict(request.user, 'view').filter(device_type=instance)
        }
        images = {
            'front': instance.front_image.url if instance.front_image else '',
            'rear': instance.rear_image.url if instance.rear_image else '',
        }
        templates = template_names(instance, request.user)
        return {
            # A device type of no height takes no units in a rack, so the rack view draws no
            # face for it and there is nothing to place a port on.
            'drawn': height > 0,
            'port_groups': [(kind, label, templates[kind]) for kind, label in KIND_LABELS.items() if templates[kind]],
            'faceplate_config': {
                'deviceType': instance.pk,
                'face': {'width': width, 'height': height},
                'images': images,
                'templates': templates,
                'kinds': KIND_LABELS,
                # The size a port is put down at, as a fraction of this face.
                'sizes': {
                    kind: [min(1.0, w / width), min(1.0, h / height)] if height else [0, 0]
                    for kind, (w, h) in DEFAULT_SIZE_MM.items()
                },
                'layouts': {face: layouts.get(face) for face in ('front', 'rear')},
                'canAdd': request.user.has_perm('netbox_spatial_lens.add_facelayout'),
                'canChange': request.user.has_perm('netbox_spatial_lens.change_facelayout'),
                'listUrl': reverse('plugins-api:netbox_spatial_lens-api:facelayout-list'),
            },
        }
