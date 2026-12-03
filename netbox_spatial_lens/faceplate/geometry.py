"""
The rules of a face layout, with no database: what a stored port rectangle may be, and how the
rack view finds the one for a port.

A rectangle is stored in fractions of the face as it is drawn, from its top-left corner, with x
to the right and y down as the face is seen from its own side. The rack view stretches the
device type's image over the whole faceplate, ears included, and the editor draws the face at
the same proportions, so a rectangle drawn over a port in the image lands on that port in 3D
whatever the image was cropped to.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from numbers import Real

from django.core.exceptions import ValidationError

from netbox_spatial_lens.geometry import MM_PER_INCH

__all__ = (
    'DEFAULT_SIZE_MM',
    'FACE_WIDTH_MM',
    'PORT_KINDS',
    'PortRect',
    'place_of',
    'rects_of',
    'validate_ports',
)

# The kinds of port a layout places, by the model name of the port, named as the sections of a
# devicetype-library definition are, so a layout reads like the definition it belongs to.
PORT_KINDS = {
    'interface': 'interfaces',
    'frontport': 'front-ports',
    'rearport': 'rear-ports',
    'consoleport': 'console-ports',
    'consoleserverport': 'console-server-ports',
    'powerport': 'power-ports',
    'poweroutlet': 'power-outlets',
}

# A 19-inch faceplate, ears included: the width the rack view draws a device at.
FACE_WIDTH_MM = 19 * MM_PER_INCH

# The size a port is put down at in the editor, in millimetres, before it is fitted to the
# image: an RJ45 cage for the data ports, an IEC C13/C14 socket for the power ones.
DEFAULT_SIZE_MM = {
    'interfaces': (14.0, 12.0),
    'front-ports': (14.0, 12.0),
    'rear-ports': (14.0, 12.0),
    'console-ports': (14.0, 12.0),
    'console-server-ports': (14.0, 12.0),
    'power-ports': (28.0, 22.0),
    'power-outlets': (28.0, 22.0),
}

# More than any device type has ports on one face, and few enough that a stored row stays small.
MAX_PORTS = 2048
# A rectangle dragged to the very edge lands a hair past 1 in floating point.
EDGE = 1e-6


@dataclass(frozen=True)
class PortRect:
    """One port's rectangle on its face, in fractions of the face from its top-left corner."""

    x: float
    y: float
    w: float
    h: float

    @property
    def centre(self) -> tuple[float, float]:
        return (self.x + self.w / 2, self.y + self.h / 2)


def validate_ports(ports) -> None:
    """
    Whether a list of port rectangles may be stored, raising a ValidationError on `ports` if not.

    Each entry is a known kind, a name, and a rectangle with a width and a height that lies inside
    the face; a port is placed once per face. The one place this rule lives, for the form, the
    model and the REST API alike.
    """
    if not isinstance(ports, list):
        raise ValidationError({'ports': 'Must be a list of ports.'})
    if len(ports) > MAX_PORTS:
        raise ValidationError({'ports': f'At most {MAX_PORTS} ports fit on one face.'})

    seen = set()
    for index, entry in enumerate(ports):
        where = f'Port {index + 1}'
        if not isinstance(entry, Mapping):
            raise ValidationError({'ports': f'{where} must be an object.'})
        kind, name = entry.get('kind'), entry.get('name')
        if kind not in DEFAULT_SIZE_MM:
            raise ValidationError({'ports': f'{where} has an unknown kind {kind!r}.'})
        if not isinstance(name, str) or not name.strip() or len(name) > 64:
            raise ValidationError({'ports': f'{where} needs a name of up to 64 characters.'})
        values = [entry.get(key) for key in ('x', 'y', 'w', 'h')]
        if not all(isinstance(v, Real) and not isinstance(v, bool) for v in values):
            raise ValidationError({'ports': f'{where} ({name}) needs x, y, w and h as numbers.'})
        x, y, w, h = values
        if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > 1 + EDGE or y + h > 1 + EDGE:
            raise ValidationError({'ports': f'{where} ({name}) must lie inside the face.'})
        if (kind, name) in seen:
            raise ValidationError({'ports': f'{name} is placed twice among the {kind}.'})
        seen.add((kind, name))


def rects_of(ports: list) -> dict[tuple[str, str], PortRect]:
    """A stored list of ports as rectangles, keyed by (kind, name)."""
    return {(p['kind'], p['name']): PortRect(p['x'], p['y'], p['w'], p['h']) for p in ports}


def place_of(
    layouts: Mapping[tuple[int, str], Mapping[tuple[str, str], PortRect]],
    device_type_id: int,
    termination_type: str,
    name: str,
) -> tuple[str, PortRect] | None:
    """
    The face of its device a port was placed on, and its rectangle, or None.

    `layouts` maps (device type id, face) to the rectangles of that face. `termination_type` is
    `app_label.model`, as the cabling names an end.
    """
    kind = PORT_KINDS.get(termination_type.rsplit('.', 1)[-1])
    if kind is None:
        return None
    for face in ('front', 'rear'):
        rect = layouts.get((device_type_id, face), {}).get((kind, name))
        if rect is not None:
            return face, rect
    return None
