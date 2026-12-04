"""Classification-independent tool catalog for the Robot Lab scene.

The catalog is the single source of truth for tool categories, approximate
dimensions, mass, friction and the URDF that represents each tool. Geometry is
an approximation for simulation and grasp *planning*; it is never reported as a
measurement of a real tool.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class ToolShape:
    """One primitive part of a compound tool body, in the body frame."""

    kind: str  # "box" | "cylinder" | "sphere"
    size: tuple[float, float, float]  # box: full extents; cylinder: (radius, length, -)
    origin: tuple[float, float, float]
    rpy: tuple[float, float, float] = (0.0, 0.0, 0.0)
    color: tuple[float, float, float, float] = (0.6, 0.6, 0.62, 1.0)


@dataclass(frozen=True)
class ToolSpec:
    """Configurable description of one simulated tool."""

    name: str
    category: str
    label: str
    length_m: float
    width_m: float
    height_m: float
    mass_kg: float
    # Fraction of the tool length (from the body origin along +X) that is the
    # preferred grasp region. Planning still evaluates several offsets because
    # a single RGB box cannot prove which end is the handle.
    handle_fraction: float
    # Width of the grasp region (handle), which is smaller than the overall
    # bounding width for tools with heads such as a hammer.
    handle_width_m: float = 0.0
    parts: tuple[ToolShape, ...] = field(default_factory=tuple)
    aliases: tuple[str, ...] = field(default_factory=tuple)

    @property
    def grasp_width_m(self) -> float:
        return self.handle_width_m if self.handle_width_m > 0 else self.width_m

    @property
    def grasp_z_offset(self) -> float:
        return self.height_m * 0.5


DARK = (0.14, 0.16, 0.18, 1.0)
STEEL = (0.62, 0.66, 0.70, 1.0)
RED = (0.72, 0.16, 0.14, 1.0)
BLUE = (0.16, 0.34, 0.62, 1.0)
YELLOW = (0.82, 0.66, 0.16, 1.0)
WOOD = (0.60, 0.41, 0.23, 1.0)


def _cylinder(radius: float, length: float, origin: tuple[float, float, float],
              *, rpy: tuple[float, float, float] = (0.0, 0.0, 0.0),
              color: tuple[float, float, float, float] = STEEL) -> ToolShape:
    return ToolShape("cylinder", (radius, length, 0.0), origin, rpy, color)


def _box(size: tuple[float, float, float], origin: tuple[float, float, float],
         *, rpy: tuple[float, float, float] = (0.0, 0.0, 0.0),
         color: tuple[float, float, float, float] = STEEL) -> ToolShape:
    return ToolShape("box", size, origin, rpy, color)


# Each tool is built along +X with its centre of mass near the origin so the
# bounding dimensions and the URDF agree. Units are metres and kilograms.
TOOL_CATALOG: dict[str, ToolSpec] = {
    "screwdriver": ToolSpec(
        name="screwdriver", category="hand_tool", label="screwdriver",
        length_m=0.20, width_m=0.032, height_m=0.030, mass_kg=0.12,
        handle_fraction=0.55, handle_width_m=0.032,
        aliases=("screwdriver", "screw drivers", "screw driver"),
        parts=(
            _cylinder(0.015, 0.100, (0.045, 0.0, 0.0), rpy=(0.0, 1.5708, 0.0), color=RED),
            _cylinder(0.004, 0.100, (-0.050, 0.0, 0.0), rpy=(0.0, 1.5708, 0.0), color=STEEL),
        ),
    ),
    "wrench": ToolSpec(
        name="wrench", category="hand_tool", label="wrench",
        length_m=0.22, width_m=0.040, height_m=0.014, mass_kg=0.28,
        handle_fraction=0.60, handle_width_m=0.020,
        aliases=("wrench", "wrenches", "open-end wrench", "combination wrench"),
        parts=(
            _box((0.170, 0.022, 0.010), (0.0, 0.0, 0.0), color=STEEL),
            _box((0.040, 0.038, 0.014), (0.098, 0.0, 0.0), color=STEEL),
            _box((0.032, 0.030, 0.012), (-0.098, 0.0, 0.0), color=STEEL),
        ),
    ),
    "hammer": ToolSpec(
        name="hammer", category="hand_tool", label="hammer",
        length_m=0.30, width_m=0.120, height_m=0.035, mass_kg=0.75,
        handle_fraction=0.45, handle_width_m=0.028,
        aliases=("hammer", "hammers", "claw hammer"),
        parts=(
            _cylinder(0.014, 0.260, (0.0, 0.0, 0.0), rpy=(0.0, 1.5708, 0.0), color=WOOD),
            _box((0.055, 0.120, 0.035), (0.135, 0.0, 0.0), color=DARK),
        ),
    ),
    "pliers": ToolSpec(
        name="pliers", category="hand_tool", label="pliers",
        length_m=0.18, width_m=0.055, height_m=0.020, mass_kg=0.20,
        handle_fraction=0.65, handle_width_m=0.022,
        aliases=("pliers", "plier", "pair of pliers", "a pair of pliers", "pincers"),
        parts=(
            _box((0.120, 0.020, 0.012), (-0.020, 0.0, 0.0), color=BLUE),
            _box((0.060, 0.050, 0.014), (0.065, 0.0, 0.0), color=STEEL),
            _box((0.120, 0.020, 0.012), (-0.020, 0.0, 0.0), rpy=(0.0, 0.0, 0.35), color=RED),
        ),
    ),
    "adjustable_wrench": ToolSpec(
        name="adjustable_wrench", category="hand_tool", label="adjustable wrench",
        length_m=0.25, width_m=0.052, height_m=0.018, mass_kg=0.36,
        handle_fraction=0.58, handle_width_m=0.026,
        aliases=("adjustable wrench", "adjustable spanner", "crescent wrench", "monkey wrench"),
        parts=(
            _box((0.190, 0.026, 0.012), (0.0, 0.0, 0.0), color=STEEL),
            _box((0.050, 0.052, 0.018), (0.108, 0.0, 0.0), color=DARK),
            _box((0.020, 0.030, 0.008), (0.108, 0.030, 0.0), color=YELLOW),
        ),
    ),
    "spanner": ToolSpec(
        name="spanner", category="hand_tool", label="spanner",
        length_m=0.24, width_m=0.038, height_m=0.012, mass_kg=0.24,
        handle_fraction=0.60, handle_width_m=0.020,
        aliases=("spanner", "spanners", "box spanner", "ring spanner"),
        parts=(
            _box((0.180, 0.020, 0.010), (0.0, 0.0, 0.0), color=STEEL),
            _cylinder(0.026, 0.012, (0.105, 0.0, 0.0), rpy=(1.5708, 0.0, 0.0), color=STEEL),
            _cylinder(0.022, 0.012, (-0.105, 0.0, 0.0), rpy=(1.5708, 0.0, 0.0), color=STEEL),
        ),
    ),
}

LABEL_TO_TOOL: dict[str, str] = {}
for _spec in TOOL_CATALOG.values():
    LABEL_TO_TOOL[_spec.label] = _spec.name
    for _alias in _spec.aliases:
        LABEL_TO_TOOL[_alias] = _spec.name
LABEL_TO_TOOL["pair of pliers"] = "pliers"
LABEL_TO_TOOL["a pair of pliers"] = "pliers"


def tool_for_label(label: str) -> ToolSpec | None:
    """Resolve a detected label to a catalog tool, tolerating plural forms."""

    cleaned = label.strip().lower()
    for article in ("a ", "an ", "the "):
        if cleaned.startswith(article):
            cleaned = cleaned[len(article):].strip()
    if cleaned in LABEL_TO_TOOL:
        return TOOL_CATALOG[LABEL_TO_TOOL[cleaned]]
    if cleaned.endswith("s") and cleaned[:-1] in LABEL_TO_TOOL:
        return TOOL_CATALOG[LABEL_TO_TOOL[cleaned[:-1]]]
    return None


def catalog_labels() -> list[str]:
    return sorted(TOOL_CATALOG)


def tool_urdf(name: str) -> str:
    """Return the ASSETS-relative URDF filename for a catalog tool."""

    spec = TOOL_CATALOG[name]
    return f"tools/{spec.name}.urdf"
