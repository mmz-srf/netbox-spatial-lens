"""
The Port layout tab of a device type, over its front and rear images, and of a module type, over
its image attachments: a rectangle over each port, and over each module bay.
"""

import math

from dcim.models import DeviceType, ModuleType
from django.apps import apps
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse
from extras.models import ImageAttachment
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

# NetBox gives a module type no size, so its face is drawn this wide, in millimetres, at the
# proportions of its image: the ports keep a size to start from.
MODULE_FACE_WIDTH_MM = 200.0
# Width to height of a module type's face with no image and none picked: a linecard's.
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

    def drawing(self, request, instance) -> tuple[float, float, dict[str, str]]:
        """The face's width and height in millimetres, and the image of each face."""
        images = {
            'front': instance.front_image.url if instance.front_image else '',
            'rear': instance.rear_image.url if instance.rear_image else '',
        }
        return FACE_WIDTH_MM, float(instance.u_height) * UNIT_MM, images

    def get_extra_context(self, request, instance):
        width, height, images = self.drawing(request, instance)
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
                'images': images,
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


def attachments_by_face(instance, user) -> dict[str, ImageAttachment | None]:
    """
    The image attachments a module type is drawn over, by face: for its rear one named for its rear
    or back, for its front one named for its front, or else the first of the others.
    """
    attachments = list(
        ImageAttachment.objects.restrict(user, 'view').filter(
            object_type=ContentType.objects.get_for_model(instance), object_id=instance.pk
        )
    )

    def named(attachment) -> str:
        return f'{attachment.name} {attachment.image.name}'.lower()

    rear = next((a for a in attachments if 'rear' in named(a) or 'back' in named(a)), None)
    front = next((a for a in attachments if 'front' in named(a)), None)
    return {'front': front or next((a for a in attachments if a is not rear), None), 'rear': rear}


@register_model_view(ModuleType, 'lens_faces', path='port-layout')
class ModuleTypePortLayoutView(PortLayoutView):
    """
    A module type has no image field and no size in NetBox. It is drawn over its image attachments,
    at the proportions of the one for its front, or of the ones the reader picks: they only change
    the drawing, since the ports are kept in fractions of the face.
    """

    queryset = ModuleType.objects.select_related('manufacturer')
    tab = ViewTab(label='Port layout', permission='netbox_spatial_lens.view_facelayout', weight=2100)
    owner_field = 'module_type'

    def drawing(self, request, instance) -> tuple[float, float, dict[str, str]]:
        attachments = attachments_by_face(instance, request.user)
        shown = attachments['front'] or attachments['rear']
        aspect = shown.image_width / shown.image_height if shown and shown.image_height else DEFAULT_ASPECT
        try:
            aspect = float(request.GET.get('aspect', aspect))
        except ValueError:
            pass
        if not math.isfinite(aspect):
            aspect = DEFAULT_ASPECT
        low, high = ASPECT_RANGE
        images = {face: attachment.image.url if attachment else '' for face, attachment in attachments.items()}
        return MODULE_FACE_WIDTH_MM, MODULE_FACE_WIDTH_MM / min(high, max(low, aspect)), images
