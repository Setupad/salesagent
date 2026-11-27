import re
from typing import Any

CONFIG_KEY = "gam_custom_creative_templates"
FORMAT_PREFIX = "gam_template_"


def template_asset_id(name: str) -> str:
    return f"gam_{name.encode().hex()}"


def product_template_refs(
    agent_url: str, templates: list[dict[str, Any]], base_formats: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    sizes: set[tuple[int, int]] = set()
    for ref in base_formats:
        format_id = ref["id"]
        if not format_id.startswith("display"):
            continue
        width, height = ref.get("width"), ref.get("height")
        if width and height:
            sizes.add((int(width), int(height)))
        elif match := re.search(r"(\d+)x(\d+)", format_id):
            sizes.add((int(match[1]), int(match[2])))
    return [
        {
            "agent_url": agent_url,
            "id": f"{FORMAT_PREFIX}{template['network_code']}_{template['id']}_{width}x{height}",
            "width": width,
            "height": height,
        }
        for template in templates
        if all(variable["kind"] != "unknown" for variable in template.get("variables", []))
        for width, height in ([(1, 1)] if template["out_of_page"] else sorted(sizes))
    ]
