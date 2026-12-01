# encoding: utf-8

"""
Management command to update communes and projects after commune merges

This command relies on the INSEE "Code officiel géographique" (COG) file
listing the events that happened to communes since 1943
(v_mvt_commune_<year>.csv):

https://www.insee.fr/fr/information/8740218
(can be also found on datagouv: "Code officiel géographique")

authors: guillaume.libersat@beta.gouv.fr
created: 2026-04-10
"""

import csv
from collections import defaultdict

from django.core.management.base import BaseCommand

from recoco.apps.geomatics import models as geomatics_models
from recoco.apps.projects import models as project_models

MOD_COL = "MOD"
DATE_COL = "DATE_EFF"
TYPE_BEFORE_COL = "TYPECOM_AV"
CODE_BEFORE_COL = "COM_AV"
TYPE_AFTER_COL = "TYPECOM_AP"
CODE_AFTER_COL = "COM_AP"
NAME_AFTER_COL = "LIBELLE_AP"

COMMUNE = "COM"

# Events where a commune is absorbed by, or renumbered into, another commune.
# Others (creations, restorations, suppressions) do not give a single
# successor: 21 (restoration) for instance goes from the merged commune to
# each restored commune.
SUCCESSION_MODS = {
    "31",  # fusion simple
    "32",  # création de commune nouvelle
    "33",  # fusion association
    "34",  # transformation de fusion association en fusion simple
    "41",  # changement de code dû à un changement de département
    "50",  # changement de code dû à un transfert de chef-lieu
}
SUPPRESSION_MOD = "30"


class Command(BaseCommand):
    help = "Update communes and projects after commune merges, from the INSEE COG"

    def add_arguments(self, parser):
        parser.add_argument(
            "filename",
            type=str,
            help="COG commune events file (v_mvt_commune_<year>.csv)",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="do not write anything, simulate",
        )

    def handle(self, *args, **options):
        filename = options["filename"]
        dry_run = options["dry_run"]

        created, renamed, updated, deleted, warned = merge_communes(
            filename, dry_run, self.stdout
        )

        if dry_run:
            self.stdout.write("[DRY RUN] No changes were made.")
        self.stdout.write(f"Communes created:  {created}")
        self.stdout.write(f"Communes renamed:  {renamed}")
        self.stdout.write(f"Communes deleted:  {deleted}")
        self.stdout.write(f"Projects updated:  {updated}")
        self.stdout.write(f"Warnings:          {warned}")


def dept_code_from_insee(insee):
    """Derive department code from a 5-char INSEE commune code."""
    if insee[:2] in ("2A", "2B"):
        return insee[:2]
    if insee.startswith("97"):
        return insee[:3]
    return insee[:2]


def read_events(filename):
    """Read COG events and return them grouped by effective date, oldest first"""
    events = defaultdict(list)
    with open(filename, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            events[row[DATE_COL]].append(row)
    return [events[date] for date in sorted(events)]


def build_successions(filename):
    """Replay COG events and return the state they lead to.

    Returns (successors, dead, names):
    - successors: commune code -> code that replaced it, for communes that no
      longer exist and were absorbed or renumbered;
    - dead: codes of communes that no longer exist without a single successor;
    - names: current name of each commune code.
    """
    successors = {}
    dead = set()
    names = {}

    for rows in read_events(filename):
        moves = {}
        alive = set()
        suppressed = set()
        for row in rows:
            before = row[CODE_BEFORE_COL]
            after = row[CODE_AFTER_COL]
            if row[TYPE_AFTER_COL] == COMMUNE:
                alive.add(after)
                names[after] = row[NAME_AFTER_COL]
            if row[TYPE_BEFORE_COL] != COMMUNE:
                continue
            if row[MOD_COL] == SUPPRESSION_MOD:
                suppressed.add(before)
            elif (
                row[MOD_COL] in SUCCESSION_MODS
                and row[TYPE_AFTER_COL] == COMMUNE
                and after != before
            ):
                moves[before] = after

        # The file only lists changes: a commune that an event leaves a
        # commune is still alive, unless it moved on the same date (e.g. a
        # department change followed by a merge). One that no row leaves a
        # commune is not gone for that, only if moved or suppressed.
        survivors = alive - set(moves)
        suppressed -= survivors
        for code in survivors | suppressed:
            successors.pop(code, None)
        successors.update(moves)
        dead -= survivors | set(moves)
        dead |= suppressed

    return successors, dead, names


def resolve(code, successors):
    """Follow successions up to the commune that exists today, or None"""
    seen = set()
    while code in successors:
        if code in seen:
            return None
        seen.add(code)
        code = successors[code]
    return code


def merge_communes(filename, dry_run, stdout):
    successors, dead, names = build_successions(filename)

    created = 0
    renamed = 0
    updated = 0
    deleted = 0
    warned = 0

    # Local communes whose code no longer exists, grouped by today's code
    mappings = defaultdict(list)  # new_insee -> [old Commune]
    for old_commune in geomatics_models.Commune.objects.filter(
        insee__in=successors.keys() | dead
    ).order_by("insee", "postal"):
        old_insee = old_commune.insee
        new_insee = resolve(old_insee, successors) if old_insee not in dead else None
        if new_insee is None:
            stdout.write(
                f"WARNING: commune {old_insee}/{old_commune.postal} "
                f"({old_commune.name}) no longer exists and has no successor, skipping"
            )
            warned += 1
            continue
        mappings[new_insee].append(old_commune)

    for new_insee, old_communes in sorted(mappings.items()):
        new_name = names[new_insee]

        # Pass 1: ensure the new commune exists, with the correct name, for
        # every postal code of the communes it absorbed
        dept_code = dept_code_from_insee(new_insee)
        try:
            dept = geomatics_models.Department.objects.get(code=dept_code)
        except geomatics_models.Department.DoesNotExist:
            stdout.write(
                f"WARNING: department {dept_code} not found for commune {new_insee}, skipping"
            )
            warned += 1
            continue

        new_communes = {
            commune.postal: commune
            for commune in geomatics_models.Commune.objects.filter(insee=new_insee)
        }
        for commune in new_communes.values():
            if commune.name != new_name:
                stdout.write(
                    f"{'[DRY RUN] Would rename' if dry_run else 'Renaming'} "
                    f"Commune {new_insee}/{commune.postal}: {commune.name} -> {new_name}"
                )
                if not dry_run:
                    commune.name = new_name
                    commune.save(update_fields=["name"])
                renamed += 1

        for old_commune in old_communes:
            postal = old_commune.postal
            if postal in new_communes:
                continue
            stdout.write(
                f"{'[DRY RUN] Would create' if dry_run else 'Creating'} "
                f"Commune {new_insee}/{postal} ({new_name})"
            )
            new_commune = geomatics_models.Commune(
                insee=new_insee,
                postal=postal,
                name=new_name,
                department=dept,
                latitude=old_commune.latitude,
                longitude=old_commune.longitude,
            )
            if not dry_run:
                new_commune.save()
            new_communes[postal] = new_commune
            created += 1

        for old_commune in old_communes:
            new_commune = new_communes[old_commune.postal]

            # Pass 2: move projects from the old commune to the new one with
            # the same postal code
            projects = project_models.Project.objects.filter(commune=old_commune)
            count = projects.count()
            if count:
                stdout.write(
                    f"{'[DRY RUN] Would update' if dry_run else 'Updating'} "
                    f"{count} project(s): {old_commune.insee}/{old_commune.postal} "
                    f"({old_commune.name}) -> {new_insee}/{new_commune.postal} "
                    f"({new_name})"
                )
                if not dry_run:
                    projects.update(commune=new_commune)
                updated += count

            # Pass 3: delete the old commune, now that no project uses it
            stdout.write(
                f"{'[DRY RUN] Would delete' if dry_run else 'Deleting'} "
                f"Commune {old_commune.insee}/{old_commune.postal} ({old_commune.name})"
            )
            if not dry_run:
                old_commune.delete()
            deleted += 1

    return created, renamed, updated, deleted, warned


# eof
