"""
The rules of a face layout, with no database: what a stored port rectangle may be, and how the
rack view finds the one for a port.

A rectangle is stored in fractions of the face as it is drawn, from its top-left corner, with x
to the right and y down as the face is seen from its own side. The rack view stretches the
device type's image over the whole faceplate, ears included, and the editor draws the face at
the same proportions, so a rectangle drawn over a port in the image lands on that port in 3D
whatever the image was cropped to.

A module has a face too, the one that looks out of its bay, and its layout belongs to its module
type. A bay is placed on the face of the type it belongs to like a port is, so a port on a module
is placed by scaling its rectangle into the bay's, and that into the bay above it, as deep as
modules go: a port in an SFP in a linecard in a chassis.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from numbers import Real

from dcim.choices import DeviceFaceChoices
from dcim.utils import resolve_module_placeholder, resolve_position_chain
from django.core.exceptions import ValidationError

from netbox_spatial_lens.geometry import MM_PER_INCH, natural_key

__all__ = (
    'BAYS',
    'DEFAULT_SIZE_MM',
    'FACE_WIDTH_MM',
    'FRONT',
    'KIND_NAMES',
    'PORT_KINDS',
    'REAR',
    'TEMPLATE_MODELS',
    'Layouts',
    'ModuleSlot',
    'Place',
    'PortRect',
    'place_of',
    'rects_of',
    'spread',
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
# A module bay is placed like a port, so the modules in it can be placed inside it.
BAYS = 'module-bays'
# The faces of a device, and of a module: its front looks out of its bay, its back the other way.
FRONT, REAR = DeviceFaceChoices.FACE_FRONT, DeviceFaceChoices.FACE_REAR

# The templates each kind is named by, by the model name of the template.
TEMPLATE_MODELS = {**{kind: f'{model}template' for model, kind in PORT_KINDS.items()}, BAYS: 'modulebaytemplate'}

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
    BAYS: (120.0, 30.0),
}

# The kinds, as a layout writes them, for the messages and the help text that name them.
KIND_NAMES = ', '.join(DEFAULT_SIZE_MM)

# More than any device type has ports on one face, and few enough that a stored row stays small.
MAX_PORTS = 2048
# How many bad ports one refusal names before it only counts the rest.
MAX_LISTED = 20
# A rectangle dragged to the very edge lands a hair past 1 in floating point.
EDGE = 1e-6
# Deeper than any chassis nests its modules; a bay recorded inside its own module stops here.
MAX_DEPTH = 8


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

    def within(self, outer: 'PortRect') -> 'PortRect':
        """This rectangle, given in fractions of `outer`, in fractions of the face `outer` is on."""
        return PortRect(outer.x + self.x * outer.w, outer.y + self.y * outer.h, self.w * outer.w, self.h * outer.h)


@dataclass(frozen=True)
class ModuleSlot:
    """A module as the layouts need it: its type, and the bay it sits in."""

    module_type_id: int
    bay_name: str
    bay_position: str
    # The module the bay belongs to, or None for a bay on the device itself.
    parent_id: int | None


@dataclass
class Layouts:
    """
    The stored faces a drawing reads, by (device type id, face) and by (module type id, face), each
    as rectangles keyed by (kind, name).
    """

    device_types: dict = field(default_factory=dict)
    module_types: dict = field(default_factory=dict)

    def __bool__(self) -> bool:
        return bool(self.device_types or self.module_types)


@dataclass(frozen=True)
class Place:
    """
    Where a port is on the face of its device. `rect` is None for a port of a module whose type
    places none of its ports: `frame` is then the module's face, which its ports share.
    """

    face: str
    rect: PortRect | None
    module_id: int | None = None
    frame: PortRect | None = None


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

    # Every bad port is named in one answer, so a long layout is not fixed one round trip a port.
    seen = set()
    problems = [problem for index, entry in enumerate(ports) if (problem := _problem(index, entry, seen))]
    if len(problems) > MAX_LISTED:
        problems = [*problems[:MAX_LISTED], f'And {len(problems) - MAX_LISTED} more.']
    if problems:
        raise ValidationError({'ports': problems})


def _problem(index: int, entry, seen: set) -> str | None:
    """What is wrong with one entry of a layout, or None; `seen` collects the ports already placed."""
    where = f'Port {index + 1}'
    if not isinstance(entry, Mapping):
        return f'{where} must be an object.'
    kind, name = entry.get('kind'), entry.get('name')
    if not isinstance(name, str) or not name.strip() or len(name) > 64:
        return f'{where} needs a name of up to 64 characters.'
    where = f'{where} ({name})'
    if kind not in DEFAULT_SIZE_MM:
        return f'{where} has the unknown kind {kind!r}; a kind is one of {KIND_NAMES}.'
    values = [entry.get(key) for key in ('x', 'y', 'w', 'h')]
    if not all(isinstance(v, Real) and not isinstance(v, bool) for v in values):
        return f'{where} needs x, y, w and h as numbers.'
    x, y, w, h = values
    if w <= 0 or h <= 0 or x < 0 or y < 0 or x + w > 1 + EDGE or y + h > 1 + EDGE:
        return f'{where} must lie inside the face.'
    if (kind, name) in seen:
        return f'{where} is placed twice among the {kind}.'
    seen.add((kind, name))
    return None


def rects_of(ports: list) -> dict[tuple[str, str], PortRect]:
    """A stored list of ports as rectangles, keyed by (kind, name)."""
    return {(p['kind'], p['name']): PortRect(p['x'], p['y'], p['w'], p['h']) for p in ports}


def _device_entry(layouts: Layouts, device_type_id: int, key: tuple[str, str]) -> tuple[str, PortRect] | None:
    """A port or bay the device type places itself, by its finished name, and the face it is on."""
    for face in (FRONT, REAR):
        rect = layouts.device_types.get((device_type_id, face), {}).get(key)
        if rect is not None:
            return face, rect
    return None


def _positions(modules: Mapping[int, ModuleSlot], module_id: int) -> list[str] | None:
    """The positions of the bays a module sits in, root to leaf, as NetBox resolved its names with."""
    raw, seen = [], set()
    while module_id is not None:
        if module_id in seen or module_id not in modules or len(seen) >= MAX_DEPTH:
            return None
        seen.add(module_id)
        slot = modules[module_id]
        raw.append(slot.bay_position or '')
        module_id = slot.parent_id
    raw.reverse()
    return resolve_position_chain(raw)


def _on_module(entries: Mapping, kind: str, name: str, positions: list[str]) -> PortRect | None:
    """The rectangle a module type gives a port or bay of this finished name, its template's `{module}` resolved."""
    for (entry_kind, template), rect in entries.items():
        if entry_kind != kind:
            continue
        try:
            if resolve_module_placeholder(template, positions) == name:
                return rect
        except ValueError:
            # More tokens than the module is deep: a name NetBox would not have made here.
            continue
    return None


def _module_face(
    layouts: Layouts, modules: Mapping[int, ModuleSlot], device_type_id: int, module_id: int, depth: int = 0
) -> tuple[str, PortRect] | None:
    """
    Where a module's face is on its device's face, through every bay above it, or None where a
    bay on the way has no rectangle. A bay the device type places by its finished name wins.
    """
    slot = modules.get(module_id)
    if slot is None or depth >= MAX_DEPTH:
        return None
    found = _device_entry(layouts, device_type_id, (BAYS, slot.bay_name))
    if found is not None or slot.parent_id is None:
        return found
    parent = _module_face(layouts, modules, device_type_id, slot.parent_id, depth + 1)
    positions = _positions(modules, slot.parent_id)
    if parent is None or positions is None:
        return None
    face, frame = parent
    entries = layouts.module_types.get((modules[slot.parent_id].module_type_id, FRONT), {})
    rect = _on_module(entries, BAYS, slot.bay_name, positions)
    return (face, rect.within(frame)) if rect is not None else None


def _behind(face: str, frame: PortRect) -> tuple[str, PortRect]:
    """The same place on the other face of the device, as that face is seen from its own side."""
    return (REAR if face == FRONT else FRONT), PortRect(1 - frame.x - frame.w, frame.y, frame.w, frame.h)


def place_of(
    layouts: Layouts,
    modules: Mapping[int, ModuleSlot],
    device_type_id: int,
    termination_type: str,
    name: str,
    module_id: int | None = None,
) -> Place | None:
    """
    Where a port is on the face of its device, or None.

    The device type's own entry for the port's finished name wins. A port on a module is otherwise
    placed by its module type's layout inside the module's face, found through the bays above it,
    or on the module's back, which lies behind its bay on the device's other face; a module whose
    type does not place the port leaves `rect` empty for its ports to share its face, or its back
    for a rear port, whose cable runs to the back of the rack. `termination_type` is
    `app_label.model`, as the cabling names an end.
    """
    kind = PORT_KINDS.get(termination_type.rsplit('.', 1)[-1])
    if kind is None:
        return None
    found = _device_entry(layouts, device_type_id, (kind, name))
    if found is not None:
        return Place(face=found[0], rect=found[1])
    if module_id is None:
        return None
    module_face = _module_face(layouts, modules, device_type_id, module_id)
    positions = _positions(modules, module_id)
    if module_face is None or positions is None:
        return None
    sides = {FRONT: module_face, REAR: _behind(*module_face)}
    module_type_id = modules[module_id].module_type_id
    for side, (face, frame) in sides.items():
        rect = _on_module(layouts.module_types.get((module_type_id, side), {}), kind, name, positions)
        if rect is not None:
            return Place(face=face, rect=rect.within(frame))
    face, frame = sides[REAR if kind == 'rear-ports' else FRONT]
    return Place(face=face, rect=None, module_id=module_id, frame=frame)


def spread(names: list[str], frame: PortRect) -> dict[str, PortRect]:
    """The ports of a module its type does not place, side by side across its face in name order."""
    ordered = sorted(names, key=natural_key)
    return {
        name: PortRect(index / len(ordered), 0.0, 1 / len(ordered), 1.0).within(frame)
        for index, name in enumerate(ordered)
    }
