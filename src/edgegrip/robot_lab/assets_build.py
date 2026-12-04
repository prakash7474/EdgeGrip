"""Generate the per-tool URDF assets from the catalog.

Run from the repository root:

    python -m edgegrip.robot_lab.assets_build

The generated files are committed and well-formed XML; the catalog stays the
single source of truth for dimensions, mass and colours.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from .config import ASSETS_DIR
from .tools import TOOL_CATALOG, ToolShape, ToolSpec


def _material_name(shape: ToolShape) -> str:
    return "tool_{:02x}{:02x}{:02x}".format(*(int(channel * 255) for channel in shape.color[:3]))


def _geometry_xml(shape: ToolShape, parent: ET.Element) -> None:
    geometry = ET.SubElement(parent, "geometry")
    if shape.kind == "box":
        ET.SubElement(geometry, "box", {"size": " ".join(f"{value:g}" for value in shape.size)})
    elif shape.kind == "cylinder":
        radius, length, _ = shape.size
        ET.SubElement(
            geometry, "cylinder", {"radius": f"{radius:g}", "length": f"{length:g}"},
        )
    else:
        ET.SubElement(geometry, "sphere", {"radius": f"{shape.size[0]:g}"})


def build_urdf(spec: ToolSpec) -> str:
    robot = ET.Element("robot", {"name": f"edgegrip_tool_{spec.name}"})
    materials = {_material_name(part): part.color for part in spec.parts}
    for name, color in materials.items():
        material = ET.SubElement(robot, "material", {"name": name})
        ET.SubElement(
            material, "color", {"rgba": " ".join(f"{channel:g}" for channel in color)},
        )

    link = ET.SubElement(robot, "link", {"name": "body"})
    inertial = ET.SubElement(link, "inertial")
    ET.SubElement(inertial, "origin", {"xyz": "0 0 0"})
    ET.SubElement(inertial, "mass", {"value": f"{spec.mass_kg:g}"})
    size = spec.length_m
    ET.SubElement(
        inertial, "inertia",
        {
            "ixx": f"{spec.mass_kg * (spec.height_m ** 2 + spec.width_m ** 2) / 12:.6g}",
            "ixy": "0",
            "ixz": "0",
            "iyy": f"{spec.mass_kg * (size ** 2 + spec.height_m ** 2) / 12:.6g}",
            "iyz": "0",
            "izz": f"{spec.mass_kg * (size ** 2 + spec.width_m ** 2) / 12:.6g}",
        },
    )
    for part in spec.parts:
        for tag in ("visual", "collision"):
            node = ET.SubElement(link, tag)
            ET.SubElement(
                node, "origin",
                {
                    "xyz": " ".join(f"{value:g}" for value in part.origin),
                    "rpy": " ".join(f"{value:g}" for value in part.rpy),
                },
            )
            _geometry_xml(part, node)
            if tag == "visual":
                ET.SubElement(node, "material", {"name": _material_name(part)})
    ET.indent(robot, space="  ")
    return ET.tostring(robot, encoding="unicode") + "\n"


def main() -> int:
    target = ASSETS_DIR / "tools"
    target.mkdir(parents=True, exist_ok=True)
    for spec in TOOL_CATALOG.values():
        path = target / f"{spec.name}.urdf"
        path.write_text(build_urdf(spec), encoding="utf-8")
        ET.parse(path)
        print(f"wrote {path.relative_to(ASSETS_DIR.parent.parent.parent.parent)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
