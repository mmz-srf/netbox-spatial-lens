"""
The Port layout tab of a device type, with its front and rear images, and of a module type, with
the face it shows out of its bay: a rectangle over each port, and over each module bay.
"""

import math

from dcim.models import DeviceType, ModuleType
from django.apps import apps
from django.urls import reverse
from netbox.views import generic
from utilities.views import ViewTab, register_model_view

from netbox_spatial_lens.faceplate.geometry import DEFAULT_SIZE_MM, FACE_WIDTH_MM, TEMPLATE_MODELS
from netbox_spatial_lens.faceplate.models import FaceLayout
from netbox_spatial_lens.geometry import natural_key
from netbox_spatial_lens.scene import UNIT_MM

__all__ = (
    'DeviceTypePortLayoutView',
    'ModuleTypePortLayoutView',
)

# What each kind is called in the list beside the face.
KIND_LABELS = {
    'interfaces': 'Interfaces',
    'front-ports': 'Front ports',
    'rear-ports': 'Rear ports',
    'console-ports': 'Console ports',
    'console-server-ports': 'Console server ports',
    'power-ports': 'Power ports',
    'power-outlets': 'Power outlets',
    'module-bays': 'Module bays',
}

# NetBox gives a module type no size and no image, so its face is drawn this wide, in
# millimetres, at the proportions the reader picks: the ports keep a size to start from.
MODULE_FACE_WIDTH_MM = 200.0
# Width to height of a module type's face, until the reader picks another: a linecard's.
DEFAULT_ASPECT = 8.0
ASPECT_RANGE = (0.25, 40.0)


def template_names(owner_field: str, owner, user) -> dict[str, list[str]]:
    """The names of the type's port and bay templates the reader may see, by kind, in natural order."""
    names = {}
    for kind, model_name in TEMPLATE_MODELS.items():
        model = apps.get_model('dcim', model_name)
        rows = model.objects.restrict(user, 'view').filter(**{owner_field: owner}).values_list('name', flat=True)
        names[kind] = sorted(rows, key=natural_key)
    return names


class PortLayoutView(generic.ObjectView):
    """
    Where each port and module bay sits on the faces of a type, drawn over them.

    A tab on NetBox's own page for the type, because the layout belongs to the type: every device
    or module of it is cabled from the same places, and the rack view reads it for all of them.
    """

    template_name = 'netbox_spatial_lens/device_type_faces.html'
    owner_field = 'device_type'
    faces = ('front', 'rear')

    def face_size(self, request, instance) -> tuple[float, float]:
        return FACE_WIDTH_MM, float(instance.u_height) * UNIT_MM

    def images(self, instance) -> dict[str, str]:
        return {
            'front': instance.front_image.url if instance.front_image else '',
            'rear': instance.rear_image.url if instance.rear_image else '',
        }

    def get_extra_context(self, request, instance):
        width, height = self.face_size(request, instance)
        layouts = {
            layout.face: {
                'id': layout.pk,
                'lastUpdated': layout.last_updated.isoformat() if layout.last_updated else None,
                'ports': layout.ports,
            }
            for layout in FaceLayout.objects.restrict(request.user, 'view').filter(**{self.owner_field: instance})
        }
        templates = template_names(self.owner_field, instance, request.user)
        noun = 'device type' if self.owner_field == 'device_type' else 'module type'
        return {
            # A device type of no height takes no units in a rack, so the rack view draws no
            # face for it and there is nothing to place a port on.
            'drawn': height > 0,
            'noun': noun,
            'aspect': round(width / height, 2) if self.owner_field == 'module_type' else None,
            'port_groups': [(kind, label, templates[kind]) for kind, label in KIND_LABELS.items() if templates[kind]],
            'faceplate_config': {
                'owner': {'field': self.owner_field, 'id': instance.pk},
                'faces': list(self.faces),
                'face': {'width': width, 'height': height},
                'images': self.images(instance),
                'missing': {face: f'This {noun} has no {face} image' for face in self.faces},
                'templates': templates,
                'kinds': KIND_LABELS,
                # The size a port is put down at, as a fraction of this face.
                'sizes': {
                    kind: [min(1.0, w / width), min(1.0, h / height)] if height else [0, 0]
                    for kind, (w, h) in DEFAULT_SIZE_MM.items()
                },
                'layouts': {face: layouts.get(face) for face in self.faces},
                'canAdd': request.user.has_perm('netbox_spatial_lens.add_facelayout'),
                'canChange': request.user.has_perm('netbox_spatial_lens.change_facelayout'),
                'listUrl': reverse('plugins-api:netbox_spatial_lens-api:facelayout-list'),
            },
        }


@register_model_view(DeviceType, 'lens_faces', path='port-layout')
class DeviceTypePortLayoutView(PortLayoutView):
    queryset = DeviceType.objects.select_related('manufacturer')
    tab = ViewTab(label='Port layout', permission='netbox_spatial_lens.view_facelayout', weight=2100)


@register_model_view(ModuleType, 'lens_faces', path='port-layout')
class ModuleTypePortLayoutView(PortLayoutView):
    """
    A module type has one face, the one it shows out of its bay, and neither an image nor a size
    in NetBox: it is drawn at the proportions the reader picks, which only change the drawing,
    since the ports are kept in fractions of the face.
    """

    queryset = ModuleType.objects.select_related('manufacturer')
    tab = ViewTab(label='Port layout', permission='netbox_spatial_lens.view_facelayout', weight=2100)
    owner_field = 'module_type'
    faces = ('front',)

    def face_size(self, request, instance) -> tuple[float, float]:
        try:
            aspect = float(request.GET.get('aspect', DEFAULT_ASPECT))
        except ValueError:
            aspect = DEFAULT_ASPECT
        if not math.isfinite(aspect):
            aspect = DEFAULT_ASPECT
        low, high = ASPECT_RANGE
        return MODULE_FACE_WIDTH_MM, MODULE_FACE_WIDTH_MM / min(high, max(low, aspect))

    def images(self, instance) -> dict[str, str]:
        return {'front': ''}
