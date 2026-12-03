from dataclasses import dataclass
from typing import Any, Protocol

CONFIG_KEY = "gam_targeting"


@dataclass(frozen=True)
class TargetingDimension:
    label: str
    table: str
    name_column: str
    group: str
    field: str
    include: str
    exclude: str
    soap_type: str


DIMENSIONS = {
    "device_category": TargetingDimension(
        label="Device category",
        table="Device_Category",
        name_column="DeviceCategoryName",
        group="technologyTargeting",
        field="deviceCategoryTargeting",
        include="targetedDeviceCategories",
        exclude="excludedDeviceCategories",
        soap_type="DeviceCategory",
    ),
}


class PqlDownloader(Protocol):
    def DownloadPqlResultToList(self, pql_query: str) -> list[list[Any]]: ...


def load_targeting_options(downloader: PqlDownloader) -> dict[str, dict[int, str]]:
    options = {}
    for key, dimension in DIMENSIONS.items():
        rows = downloader.DownloadPqlResultToList(f"SELECT Id, {dimension.name_column} FROM {dimension.table}")
        items = ((int(option_id), str(label)) for option_id, label in rows[1:])
        options[key] = dict(sorted(items, key=lambda item: item[1].casefold()))
    return options


def build_product_targeting(config: dict[str, Any]) -> dict[str, Any]:
    targeting: dict[str, Any] = {}
    selections = config.get(CONFIG_KEY, {})
    for key, dimension in DIMENSIONS.items():
        selection = selections.get(key, {})
        criteria = {
            soap_field: [{"xsi_type": dimension.soap_type, "id": option_id} for option_id in selection[mode]]
            for mode, soap_field in (("include", dimension.include), ("exclude", dimension.exclude))
            if selection.get(mode)
        }
        if criteria:
            targeting.setdefault(dimension.group, {})[dimension.field] = criteria
    return targeting
