from typing import Annotated, TypedDict

from pydantic import BaseModel, ConfigDict, Field

from src.adapters.gam.client import GAMClientManager

_GamId = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,18}$")]


class GAMCustomFieldSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    field_id: _GamId
    option_id: _GamId


class GAMLineItemDefaults(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    network_code: str
    campaign_type: GAMCustomFieldSelection | None = None
    allow_child_directed: bool = False


class GAMLineItemDefaultsError(ValueError):
    pass


class _DropdownOption(TypedDict):
    id: str
    name: str


class _DropdownField(_DropdownOption):
    options: list[_DropdownOption]


def list_line_item_dropdowns(client: GAMClientManager, *, field_id: str | None = None) -> list[_DropdownField]:
    service = client.get_service("CustomFieldService")
    statement = client.get_statement_builder()
    where = "entityType = :entityType AND isActive = :isActive"
    if field_id is not None:
        where += " AND id = :id"
        statement.WithBindVariable("id", int(field_id))
    statement.Where(where).WithBindVariable("entityType", "LINE_ITEM").WithBindVariable("isActive", True).OrderBy("id")

    fields: list[_DropdownField] = []
    while True:
        page = service.getCustomFieldsByStatement(statement.ToStatement())
        if not page or not page["results"]:
            return fields
        for field in page["results"]:
            if field["dataType"] == "DROP_DOWN":
                fields.append(
                    {
                        "id": str(field["id"]),
                        "name": field["name"],
                        "options": [
                            {"id": str(option["id"]), "name": option["displayName"]}
                            for option in field["options"] or []
                        ],
                    }
                )
        statement.offset += len(page["results"])
        if statement.offset >= page["totalResultSetSize"]:
            return fields


def validate_line_item_defaults(defaults: GAMLineItemDefaults, client: GAMClientManager) -> None:
    if defaults.network_code != client.network_code:
        raise GAMLineItemDefaultsError("The GAM network changed. Review and save the line item defaults again.")
    selection = defaults.campaign_type
    if selection is not None:
        fields = list_line_item_dropdowns(client, field_id=selection.field_id)
        if not any(
            field["id"] == selection.field_id
            and any(option["id"] == selection.option_id for option in field["options"])
            for field in fields
        ):
            raise GAMLineItemDefaultsError("The selected campaign type field or value is no longer available in GAM.")
