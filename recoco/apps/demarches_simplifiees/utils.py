import hashlib
import json
from dataclasses import dataclass
from typing import Any


def hash_data(data: dict[str, Any]) -> str:
    s_data = json.dumps(data, sort_keys=True).encode("utf-8")
    return hashlib.sha256(s_data).hexdigest()


@dataclass
class MappingField:
    id: str  # field identifier (often simlified lookup)
    label: str  # field label to known what it is about
    lookup: str | None = None  # field lookup on recoco side
    options: list[str] | None = (
        None  # the possible values for "choice" fields. collected from ds
    )


project_mapping_fields: list[MappingField] = [
    MappingField(
        id="project.name",
        label="Nom du dossier",
        lookup="name",
    ),
    MappingField(
        id="project.description",
        label="Description du projet",
        lookup="description",
    ),
    MappingField(
        id="project.owner_first_name",
        label="Prénom du demandeur",
        lookup="owner.first_name",
    ),
    MappingField(
        id="project.owner_last_name",
        label="Nom du demandeur",
        lookup="owner.last_name",
    ),
    MappingField(
        id="project.owner_full_name",
        label="Nom complet du demandeur (Prénom + Nom)",
        lookup="owner.full_name",
    ),
    MappingField(
        id="project.owner_full_name_reversed",
        label="Nom complet du demandeur (Nom + Prénom)",
        lookup="owner.full_name_reversed",
    ),
    MappingField(
        id="project.owner_email",
        label="Email du demandeur",
        lookup="owner.email",
    ),
    MappingField(
        id="project.owner_organization_position",
        label="Email du demandeur",
        lookup="owner.profile.organization_position",
    ),
    MappingField(
        id="project.owner_phone_number",
        label="Téléphone du demandeur",
        lookup="owner.profile.phone_no.as_international",
    ),
    MappingField(
        id="project.insee_code",
        label="Code INSEE de la commune",
        lookup="commune.insee",
    ),
    MappingField(
        id="project.postal_code",
        label="Code postal de la commune",
        lookup="commune.postal",
    ),
    MappingField(
        id="project.department_code",
        label="Code du département",
        lookup="commune.admin_unit_1.code",
    ),
    MappingField(
        id="project.region_code",
        label="Code de la région",
        lookup="commune.admin_unit_1.admin_unit_0.code",
    ),
    MappingField(
        id="project.postal_and_insee_codes",
        label="Code INSEE de la commune",
        lookup="commune.postal_and_insee_codes",
    ),
    MappingField(
        id="project.location",
        label="Localisation",
        lookup="location",
    ),
    MappingField(
        id="project.location_gps", label="Localisation GPS", lookup="location_gps_json"
    ),
]
