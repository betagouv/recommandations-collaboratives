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
import re
import unicodedata
from collections import defaultdict, namedtuple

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
DELEGATED = "COMD"
ASSOCIATED = "COMA"
ATTACHED = {DELEGATED, ASSOCIATED}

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
# Events where a commune is split off another one
RESTORATION_MODS = {
    "20",  # création
    "21",  # rétablissement
}

CogState = namedtuple(
    "CogState", ["successors", "dead", "names", "delegated", "restorations"]
)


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

    Returns a CogState with:
    - successors: commune code -> code that replaced it, for communes that no
      longer exist and were absorbed or renumbered;
    - dead: codes of communes that no longer exist without a single successor;
    - names: current name of each commune code;
    - delegated: delegated commune code -> (code of its commune, name);
    - restorations: commune code -> codes of the communes it was split off.
    """
    successors = {}
    dead = set()
    names = {}
    attached = {}  # associated or delegated commune code -> (type, parent, name)
    restorations = defaultdict(set)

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
            elif (
                row[MOD_COL] in RESTORATION_MODS
                and row[TYPE_AFTER_COL] == COMMUNE
                and after != before
            ):
                restorations[after].add(before)

        # The file only lists changes: a commune that an event leaves a
        # commune is still alive, unless it moved on the same date (e.g. a
        # department change followed by a merge). One that no row leaves a
        # commune is not gone for that, only if moved or suppressed.
        # A commune made associated or delegated belongs to the commune it
        # moved to, or to itself when it stays a commune (the seat of a new
        # commune); an associated or delegated one follows its commune.
        # Those that some row turns into something else stop being so, even
        # if made so on the same date, unless a row keeps them attached.
        added = {}
        kept = set()
        left = set()
        for row in rows:
            before = row[CODE_BEFORE_COL]
            if row[TYPE_BEFORE_COL] == COMMUNE:
                parent = before
            elif row[TYPE_BEFORE_COL] in ATTACHED and before in attached:
                parent = attached[before][1]
            else:
                parent = None
            if row[TYPE_AFTER_COL] in ATTACHED:
                if parent is not None:
                    added[row[CODE_AFTER_COL]] = (
                        row[TYPE_AFTER_COL],
                        moves.get(parent, parent),
                        row[NAME_AFTER_COL],
                    )
                    if row[TYPE_BEFORE_COL] in ATTACHED:
                        kept.add(row[CODE_AFTER_COL])
            elif row[TYPE_BEFORE_COL] in ATTACHED:
                left.add(before)
        attached.update(added)
        for code in left - kept:
            attached.pop(code, None)

        survivors = alive - set(moves)
        suppressed -= survivors
        for code in survivors | suppressed:
            successors.pop(code, None)
        successors.update(moves)
        dead -= survivors | set(moves)
        dead |= suppressed

    delegated = {
        code: (parent, name)
        for code, (typecom, parent, name) in attached.items()
        if typecom == DELEGATED
    }
    return CogState(successors, dead, names, delegated, restorations)


def resolve(code, successors):
    """Follow successions up to the commune that exists today, or None"""
    seen = set()
    while code in successors:
        if code in seen:
            return None
        seen.add(code)
        code = successors[code]
    return code


def normalize_name(name):
    """Return a commune name stripped of case, accents, punctuation and the
    abbreviations of saint/sainte, to compare names across sources"""
    name = unicodedata.normalize("NFKD", name)
    name = "".join(c for c in name if not unicodedata.combining(c)).upper()
    words = re.sub(r"[^A-Z0-9]+", " ", name).split()
    return " ".join({"SAINT": "ST", "SAINTE": "STE"}.get(w, w) for w in words)


def merge_communes(filename, dry_run, stdout):
    state = build_successions(filename)
    successors, dead, names = state.successors, state.dead, state.names

    created = 0
    renamed = 0
    updated = 0
    deleted = 0
    warned = 0

    # Names of the delegated communes of each commune: rows named after them
    # stand for them and keep their name, to be found again if restored
    delegated_names = defaultdict(set)  # insee -> {normalized name}
    for parent, name in state.delegated.values():
        new_insee = resolve(parent, successors)
        if new_insee:
            delegated_names[new_insee].add(normalize_name(name))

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
        # every postal code of the communes it absorbed. Rows named after a
        # delegated commune keep their name.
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
        kept_names = delegated_names[new_insee] - {normalize_name(new_name)}
        kept = {
            commune.pk
            for commune in new_communes.values()
            if normalize_name(commune.name) in kept_names
        }
        creates = any(old.postal not in new_communes for old in old_communes)
        if new_communes and len(kept) == len(new_communes) and not creates:
            # one row at least must bear the name of the commune
            kept.discard(min(new_communes.values(), key=lambda c: c.postal).pk)
        for commune in new_communes.values():
            if commune.name != new_name and commune.pk not in kept:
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

    restored, restore_renamed, restore_warned = restore_communes(state, dry_run, stdout)

    return (
        created + restored,
        renamed + restore_renamed,
        updated,
        deleted,
        warned + restore_warned,
    )


def restore_communes(state, dry_run, stdout):
    """Restore the communes split off others (défusions) that are missing.

    The former commune often kept a row for the delegated commune, with its
    name and postal code: that row becomes the restored commune, along with
    its projects. Otherwise the restored commune is created with the postal
    code of its former commune, since the COG has none, and a warning asks to
    check it. Projects of the former commune are not moved, since only people
    know which part of it they are about: they are reported instead.
    Former communes are renamed when they changed name, not only case.
    """
    created = 0
    renamed = 0
    warned = 0
    renamed_parents = set()

    for code, parents in sorted(state.restorations.items()):
        if code in state.successors or code in state.dead:
            continue
        if geomatics_models.Commune.objects.filter(insee=code).exists():
            continue

        name = state.names[code]
        parent_codes = {resolve(parent, state.successors) for parent in parents}
        parent_communes = list(
            geomatics_models.Commune.objects.filter(
                insee__in=parent_codes - {None, code}
            ).order_by("insee", "postal")
        )
        if not parent_communes:
            stdout.write(
                f"WARNING: former commune of restored commune {code} ({name}) "
                f"not found, skipping"
            )
            warned += 1
            continue

        dept_code = dept_code_from_insee(code)
        try:
            dept = geomatics_models.Department.objects.get(code=dept_code)
        except geomatics_models.Department.DoesNotExist:
            stdout.write(
                f"WARNING: department {dept_code} not found for commune {code}, skipping"
            )
            warned += 1
            continue

        delegated = next(
            (
                commune
                for commune in parent_communes
                if normalize_name(commune.name) == normalize_name(name)
            ),
            None,
        )
        if delegated:
            parent_communes.remove(delegated)
            stdout.write(
                f"{'[DRY RUN] Would restore' if dry_run else 'Restoring'} "
                f"Commune {delegated.insee}/{delegated.postal} ({delegated.name}) "
                f"as {code}/{delegated.postal} ({name})"
            )
            if not dry_run:
                delegated.insee = code
                delegated.name = name
                delegated.department = dept
                delegated.save(update_fields=["insee", "name", "department"])
        else:
            model = parent_communes[0]
            stdout.write(
                f"WARNING: postal code of restored commune {code} ({name}) taken "
                f"from {model.insee}/{model.postal} ({model.name}), check it"
            )
            warned += 1
            stdout.write(
                f"{'[DRY RUN] Would create' if dry_run else 'Creating'} "
                f"restored Commune {code}/{model.postal} ({name})"
            )
            if not dry_run:
                geomatics_models.Commune.objects.create(
                    insee=code,
                    postal=model.postal,
                    name=name,
                    department=dept,
                    latitude=model.latitude,
                    longitude=model.longitude,
                )
        created += 1

        for parent in parent_communes:
            if parent.pk in renamed_parents:
                continue
            renamed_parents.add(parent.pk)
            parent_name = state.names[parent.insee]
            if normalize_name(parent.name) == normalize_name(parent_name):
                continue
            stdout.write(
                f"{'[DRY RUN] Would rename' if dry_run else 'Renaming'} "
                f"Commune {parent.insee}/{parent.postal}: {parent.name} -> {parent_name}"
            )
            if not dry_run:
                parent.name = parent_name
                parent.save(update_fields=["name"])
            renamed += 1

        count = project_models.Project.objects.filter(
            commune__in=parent_communes
        ).count()
        if count:
            stdout.write(
                f"WARNING: {count} project(s) on "
                f"{', '.join(sorted({c.insee for c in parent_communes}))} may be "
                f"about restored commune {code} ({name}), check them"
            )
            warned += 1

    return created, renamed, warned


# eof
