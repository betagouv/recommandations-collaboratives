from typing import Any

from recoco.apps.projects.models import Project


def make(project: Project) -> dict[str, Any]:
    d = {
        "champ_Q2hhbXAtMzUyMTg1Mg": project.name,
    }

    if owner := project.owner:
        d.update(
            {
                "identite_prenom": owner.first_name,
                "identite_nom": owner.last_name,
                "champ_Q2hhbXAtMzUyMTg0Ng": f"{owner.last_name} {owner.first_name}",
                "champ_Q2hhbXAtMzUyMTg0OA": owner.email,
                "champ_Q2hhbXAtMzUyMTg0Nw": owner.profile.organization_position,
                "champ_Q2hhbXAtMzUyMTg0OQ": owner.profile.phone_no.as_international,
            }
        )

    if commune := project.commune:
        d.update(
            {
                "champ_Q2hhbXAtMzUzNTIxMA": commune.insee,
                "champ_Q2hhbXAtMzUyMDc0NA": [commune.postal],
                "champ_Q2hhbXAtMzUyMDc3OA": commune.admin_unit_1.code,
                "champ_Q2hhbXAtMzUyMDc4MA": commune.admin_unit_1.admin_unit_0.code,
            }
        )

    return d
