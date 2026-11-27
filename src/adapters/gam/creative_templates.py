from dataclasses import dataclass

from src.adapters.gam.client import GAMClientManager


@dataclass(frozen=True)
class TemplateVariable:
    name: str
    label: str
    kind: str
    required: bool
    choices: tuple[str, ...] = ()


@dataclass(frozen=True)
class CustomCreativeTemplate:
    id: str
    name: str
    out_of_page: bool
    native_eligible: bool
    variables: list[TemplateVariable]
    requires_destination_url: bool = False


_VARIABLE_KINDS = {
    "AssetCreativeTemplateVariable": "asset",
    "LongCreativeTemplateVariable": "number",
    "StringCreativeTemplateVariable": "text",
    "ListStringCreativeTemplateVariable": "list",
    "UrlCreativeTemplateVariable": "url",
}


def list_custom_templates(client: GAMClientManager) -> list[CustomCreativeTemplate]:
    """List active, user-defined creative templates in the client's GAM network."""
    service = client.get_service("CreativeTemplateService")
    statement = (
        client.get_statement_builder()
        .Where("type = :type AND status = :status")
        .WithBindVariable("type", "USER_DEFINED")
        .WithBindVariable("status", "ACTIVE")
        .OrderBy("id")
        .Limit(100)
    )
    templates = []
    while True:
        page = service.getCreativeTemplatesByStatement(statement.ToStatement())
        rows = page.results or []
        for row in rows:
            if row.type != "USER_DEFINED" or row.status != "ACTIVE":
                continue
            templates.append(
                CustomCreativeTemplate(
                    id=str(row.id),
                    name=row.name,
                    out_of_page=bool(row.isInterstitial),
                    native_eligible=bool(row.isNativeEligible),
                    requires_destination_url=any(
                        macro in (getattr(row, "snippet", None) or "") for macro in ("%u", "%%DEST_URL%%")
                    ),
                    variables=[
                        TemplateVariable(
                            name=variable.uniqueName,
                            label=variable.label,
                            kind=_VARIABLE_KINDS.get(variable._xsd_type.name, "unknown"),
                            required=bool(variable.isRequired),
                            choices=tuple(choice.value for choice in (getattr(variable, "choices", None) or [])),
                        )
                        for variable in row.variables or []
                    ],
                )
            )
        statement.offset += len(rows)
        if not rows or statement.offset >= page.totalResultSetSize:
            return sorted(templates, key=lambda template: (template.name.casefold(), template.id))
