# encoding: utf-8

"""
Testing geomatics application

authors: guillaume.libersat@beta.gouv.fr, raphael.marvie@beta.gouv.fr
created: 2021-10-11 19:06:54 CEST
"""

import io
from unittest.mock import mock_open, patch

import pytest
from django.contrib.auth import models as auth_models
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from model_bakery import baker

from recoco.apps.geomatics.management.commands.loadcommunes import (
    get_department,
    get_region,
)
from recoco.apps.geomatics.management.commands.mergecommunes import (
    build_successions,
    merge_communes,
    resolve,
)
from recoco.apps.projects import models as project_models

from . import models


@pytest.fixture(autouse=True)
def clear_lru_caches():
    get_region.cache_clear()
    get_department.cache_clear()


##### Loading ######
def test_load_communes_fails_when_no_file_provided():
    with pytest.raises(CommandError):
        call_command("loadcommunes")


@pytest.mark.django_db
def test_load_empty_file_do_not_create_anything():
    with patch("builtins.open", mock_open(read_data="")):
        call_command("loadcommunes", "empty.csv")
    assert models.Region.objects.count() == 0
    assert models.Department.objects.count() == 0
    assert models.Commune.objects.count() == 0


@pytest.mark.django_db
def test_load_file_create_region_department_and_commune():
    with patch("builtins.open", mock_open(read_data=CSV)):
        call_command("loadcommunes", "communes.csv")
    region = models.Region.objects.all()[0]
    assert region.name == "Auvergne-Rhône-Alpes"
    assert region.code == "84"
    department = models.Department.objects.all()[0]
    assert department.name == "Ain"
    assert department.code == "01"
    commune = models.Commune.objects.all()[0]
    assert commune.name == "L'Abergement-Clémenciat"
    assert commune.insee == "01001"
    assert commune.postal == "01400"
    assert commune.latitude == 46.153
    assert commune.longitude == 4.926


@pytest.mark.django_db
def test_load_file_existing_commune_not_duplicated():
    with patch("builtins.open", mock_open(read_data=CSV)):
        call_command("loadcommunes", "communes.csv")
        call_command("loadcommunes", "communes.csv")
    assert models.Commune.objects.count() == 1


####### Commune merging ########

CSV = """,code_insee,nom_standard,code_postal,dep_code,dep_nom,reg_code,reg_nom,latitude_centre,longitude_centre
0,01001,L'Abergement-Clémenciat,01400,01,Ain,84,Auvergne-Rhône-Alpes,46.153,4.926
"""

MVT_CSV_HEADER = (
    "MOD,DATE_EFF,TYPECOM_AV,COM_AV,TNCC_AV,NCC_AV,NCCENR_AV,LIBELLE_AV,"
    "TYPECOM_AP,COM_AP,TNCC_AP,NCC_AP,NCCENR_AP,LIBELLE_AP\n"
)


def mvt_row(mod, date, type_before, code_before, type_after, code_after, name):
    return (
        f"{mod},{date},{type_before},{code_before},0,,,,"
        f"{type_after},{code_after},0,,,{name}\n"
    )


def new_commune_rows(
    old, new, name="Commune Nouvelle", date="2016-01-01", delegated_name="Ancienne"
):
    """COG rows for commune `old` merged into the new commune `new`"""
    return [
        mvt_row("32", date, "COM", new, "COM", new, name),
        mvt_row("32", date, "COM", old, "COM", new, name),
        mvt_row("32", date, "COM", old, "COMD", old, delegated_name),
    ]


def restoration_rows(parent, restored, name="Restaurée", parent_name="Mère"):
    """COG rows for commune `restored` split off commune `parent`"""
    date = "2025-01-01"
    return [
        *new_commune_rows(restored, parent, parent_name),
        mvt_row("21", date, "COM", parent, "COM", restored, name),
        mvt_row("21", date, "COMD", restored, "COM", restored, name),
        mvt_row("21", date, "COM", parent, "COM", parent, parent_name),
    ]


@pytest.fixture
def mvt_file(tmp_path):
    def make(*rows):
        path = tmp_path / "v_mvt_commune.csv"
        path.write_text(MVT_CSV_HEADER + "".join(rows), encoding="utf-8")
        return str(path)

    return make


@pytest.fixture
def dept_39(db):
    region = baker.make(models.Region, code="84", name="Bourgogne-Franche-Comté")
    return baker.make(models.Department, code="39", name="Jura", region=region)


# --- Reading COG events ---


def test_build_successions_maps_merged_commune_to_new_commune(mvt_file):
    state = build_successions(mvt_file(*new_commune_rows("39023", "39378")))
    assert state.successors == {"39023": "39378"}
    assert state.dead == set()
    assert state.names["39378"] == "Commune Nouvelle"


def test_build_successions_follows_later_code_change(mvt_file):
    filename = mvt_file(
        *new_commune_rows("39023", "39378"),
        mvt_row("50", "2024-01-01", "COM", "39378", "COM", "39023", "Nouveau Siège"),
    )
    state = build_successions(filename)
    assert resolve("39378", state.successors) == "39023"
    assert resolve("39023", state.successors) == "39023"
    assert state.names["39023"] == "Nouveau Siège"


def test_build_successions_forgets_restored_commune(mvt_file):
    filename = mvt_file(
        *new_commune_rows("39023", "39378"),
        mvt_row("21", "2024-01-01", "COM", "39378", "COM", "39023", "Restaurée"),
        mvt_row("21", "2024-01-01", "COMD", "39023", "COM", "39023", "Restaurée"),
        mvt_row("21", "2024-01-01", "COM", "39378", "COM", "39378", "Commune"),
    )
    state = build_successions(filename)
    assert state.successors == {}
    assert state.dead == set()


def test_build_successions_follows_department_change_and_merge_on_same_date(
    mvt_file,
):
    filename = mvt_file(
        mvt_row("41", "2018-01-01", "COM", "14513", "COM", "50649", "Pont-Farcy"),
        *new_commune_rows("50649", "50592", "Tessy-Bocage", "2018-01-01"),
    )
    state = build_successions(filename)
    assert resolve("14513", state.successors) == "50592"


def test_build_successions_keeps_commune_only_listed_before_an_event(mvt_file):
    filename = mvt_file(
        mvt_row("20", "1946-10-18", "COM", "13055", "ARM", "13201", "Marseille 1er"),
    )
    state = build_successions(filename)
    assert state.successors == {}
    assert state.dead == set()


def test_build_successions_marks_suppressed_commune_dead(mvt_file):
    filename = mvt_file(mvt_row("30", "2007-02-23", "COM", "97123", "", "", ""))
    state = build_successions(filename)
    assert state.successors == {}
    assert state.dead == {"97123"}


def test_build_successions_tracks_delegated_communes(mvt_file):
    filename = mvt_file(
        *new_commune_rows("39023", "39378"),
        mvt_row("35", "2019-01-01", "COMD", "39100", "COM", "39100", "Seat"),
        *new_commune_rows("39100", "39100", "Seat", "2018-01-01", "Siège"),
    )
    state = build_successions(filename)
    assert state.delegated == {"39023": ("39378", "Ancienne")}


def test_build_successions_forgets_delegated_commune_suppressed_on_creation(
    mvt_file,
):
    filename = mvt_file(
        *new_commune_rows("39023", "39378"),
        mvt_row("35", "2016-01-01", "COMD", "39023", "COM", "39378", "Nouvelle"),
    )
    state = build_successions(filename)
    assert state.delegated == {}


def test_build_successions_tracks_delegated_commune_of_associated_commune(
    mvt_file,
):
    filename = mvt_file(
        mvt_row("33", "1973-01-01", "COM", "39023", "COM", "39378", "Mère"),
        mvt_row("33", "1973-01-01", "COM", "39023", "COMA", "39023", "Associée"),
        mvt_row("70", "2020-01-01", "COMA", "39023", "COMD", "39023", "Déléguée"),
    )
    state = build_successions(filename)
    assert state.delegated == {"39023": ("39378", "Déléguée")}


def test_build_successions_records_restored_commune(mvt_file):
    state = build_successions(mvt_file(*restoration_rows("39378", "39023")))
    assert state.restorations == {"39023": {"39378"}}
    assert state.successors == {}
    assert state.names["39023"] == "Restaurée"


# --- Pass 1: create / rename new communes ---


@pytest.mark.django_db
def test_merge_creates_new_commune_with_old_commune_postal(dept_39, mvt_file):
    baker.make(models.Commune, insee="39023", postal="39190", department=dept_39)
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*new_commune_rows("39023", "39378")), False, io.StringIO()
    )
    assert created == 1
    assert models.Commune.objects.get(insee="39378", postal="39190").name == (
        "Commune Nouvelle"
    )


@pytest.mark.django_db
def test_merge_renames_existing_commune_when_name_differs(dept_39, mvt_file):
    baker.make(models.Commune, insee="39023", postal="39320", department=dept_39)
    baker.make(
        models.Commune,
        insee="39378",
        postal="39320",
        name="Ancien Nom",
        department=dept_39,
    )
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*new_commune_rows("39023", "39378")), False, io.StringIO()
    )
    assert (created, renamed) == (0, 1)
    assert models.Commune.objects.get(insee="39378", postal="39320").name == (
        "Commune Nouvelle"
    )


def delegated_commune_rows():
    """COG rows for commune 39100 "Ancienne" made delegated commune of 39378,
    then commune 39023 merged into 39378"""
    return [
        *new_commune_rows("39100", "39378", "Nouvelle"),
        *new_commune_rows("39023", "39378", "Nouvelle", "2017-01-01", "Autre"),
    ]


@pytest.mark.django_db
def test_merge_keeps_name_of_row_standing_for_delegated_commune(dept_39, mvt_file):
    baker.make(models.Commune, insee="39023", postal="39190", department=dept_39)
    baker.make(
        models.Commune,
        insee="39378",
        postal="39300",
        name="Ancien Nom",
        department=dept_39,
    )
    baker.make(
        models.Commune,
        insee="39378",
        postal="39320",
        name="ANCIENNE",
        department=dept_39,
    )
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*delegated_commune_rows()), False, io.StringIO()
    )
    assert renamed == 1
    assert models.Commune.objects.get(insee="39378", postal="39300").name == (
        "Nouvelle"
    )
    assert models.Commune.objects.get(insee="39378", postal="39320").name == (
        "ANCIENNE"
    )


@pytest.mark.django_db
def test_merge_renames_row_of_delegated_commune_when_no_row_bears_commune_name(
    dept_39, mvt_file
):
    baker.make(models.Commune, insee="39023", postal="39320", department=dept_39)
    baker.make(
        models.Commune,
        insee="39378",
        postal="39320",
        name="ANCIENNE",
        department=dept_39,
    )
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*delegated_commune_rows()), False, io.StringIO()
    )
    assert renamed == 1
    assert models.Commune.objects.get(insee="39378", postal="39320").name == (
        "Nouvelle"
    )


@pytest.mark.django_db
def test_merge_keeps_name_of_only_row_when_creating_one_with_commune_name(
    dept_39, mvt_file
):
    baker.make(models.Commune, insee="39023", postal="39190", department=dept_39)
    baker.make(
        models.Commune,
        insee="39378",
        postal="39320",
        name="ANCIENNE",
        department=dept_39,
    )
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*delegated_commune_rows()), False, io.StringIO()
    )
    assert (created, renamed) == (1, 0)
    assert models.Commune.objects.get(insee="39378", postal="39190").name == (
        "Nouvelle"
    )


@pytest.mark.django_db
def test_merge_adds_postal_of_absorbed_commune_to_existing_commune(dept_39, mvt_file):
    baker.make(models.Commune, insee="39023", postal="39190", department=dept_39)
    baker.make(models.Commune, insee="39378", postal="39320", department=dept_39)
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*new_commune_rows("39023", "39378")), False, io.StringIO()
    )
    assert created == 1
    assert set(
        models.Commune.objects.filter(insee="39378").values_list("postal", flat=True)
    ) == {"39190", "39320"}


@pytest.mark.django_db
def test_merge_warns_when_department_is_missing(dept_39, mvt_file):
    baker.make(models.Commune, insee="39023", postal="39190", department=dept_39)
    stdout = io.StringIO()
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*new_commune_rows("39023", "01378")), False, stdout
    )
    assert (created, deleted, warned) == (0, 0, 1)
    assert "WARNING: department 01 not found" in stdout.getvalue()


@pytest.mark.django_db
def test_merge_warns_and_keeps_commune_without_successor(dept_39, mvt_file):
    commune = baker.make(
        models.Commune, insee="39023", postal="39190", department=dept_39
    )
    project = baker.make(project_models.Project, commune=commune)
    stdout = io.StringIO()
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(mvt_row("30", "2007-02-23", "COM", "39023", "", "", "")),
        False,
        stdout,
    )
    assert (updated, deleted, warned) == (0, 0, 1)
    project.refresh_from_db()
    assert project.commune == commune
    assert "has no successor" in stdout.getvalue()


# --- Pass 2: update project references ---


@pytest.mark.django_db
def test_merge_moves_project_to_new_commune_with_same_postal(dept_39, mvt_file):
    old_commune = baker.make(
        models.Commune, insee="39023", postal="39190", department=dept_39
    )
    baker.make(models.Commune, insee="39378", postal="39320", department=dept_39)
    new_commune = baker.make(
        models.Commune, insee="39378", postal="39190", department=dept_39
    )
    project = baker.make(project_models.Project, commune=old_commune)

    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*new_commune_rows("39023", "39378")), False, io.StringIO()
    )

    project.refresh_from_db()
    assert project.commune == new_commune
    assert (updated, warned) == (1, 0)


@pytest.mark.django_db
def test_merge_follows_code_change_up_to_current_commune(dept_39, mvt_file):
    old_commune = baker.make(
        models.Commune, insee="39023", postal="39190", department=dept_39
    )
    project = baker.make(project_models.Project, commune=old_commune)

    merge_communes(
        mvt_file(
            *new_commune_rows("39023", "39378"),
            mvt_row("50", "2024-01-01", "COM", "39378", "COM", "39400", "Siège"),
        ),
        False,
        io.StringIO(),
    )

    project.refresh_from_db()
    assert project.commune.insee == "39400"
    assert project.commune.name == "Siège"


# --- Pass 3: delete old communes ---


@pytest.mark.django_db
def test_merge_deletes_old_commune(dept_39, mvt_file):
    baker.make(models.Commune, insee="39023", postal="39190", department=dept_39)
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*new_commune_rows("39023", "39378")), False, io.StringIO()
    )
    assert deleted == 1
    assert not models.Commune.objects.filter(insee="39023").exists()


@pytest.mark.django_db
def test_merge_keeps_commune_that_absorbed_others(dept_39, mvt_file):
    baker.make(
        models.Commune,
        insee="39378",
        postal="39320",
        name="Commune Nouvelle",
        department=dept_39,
    )
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*new_commune_rows("39023", "39378")), False, io.StringIO()
    )
    assert (created, renamed, deleted) == (0, 0, 0)
    assert models.Commune.objects.filter(insee="39378").exists()


# --- Restored communes ---


@pytest.mark.django_db
def test_merge_restores_row_of_former_commune_bearing_restored_commune_name(
    dept_39, mvt_file
):
    baker.make(
        models.Commune, insee="39378", postal="39320", name="Mère", department=dept_39
    )
    delegated = baker.make(
        models.Commune,
        insee="39378",
        postal="39190",
        name="RESTAUREE",
        department=dept_39,
    )
    project = baker.make(project_models.Project, commune=delegated)
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*restoration_rows("39378", "39023")), False, io.StringIO()
    )
    assert (created, renamed, warned) == (1, 0, 0)
    project.refresh_from_db()
    assert (project.commune.insee, project.commune.postal) == ("39023", "39190")
    assert project.commune.name == "Restaurée"
    assert list(
        models.Commune.objects.filter(insee="39378").values_list("postal", flat=True)
    ) == ["39320"]


@pytest.mark.django_db
def test_merge_creates_restored_commune_with_postal_of_former_commune(
    dept_39, mvt_file
):
    baker.make(
        models.Commune, insee="39378", postal="39320", name="Mère", department=dept_39
    )
    stdout = io.StringIO()
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*restoration_rows("39378", "39023")), False, stdout
    )
    assert (created, warned) == (1, 1)
    assert models.Commune.objects.get(insee="39023").postal == "39320"
    assert "postal code of restored commune 39023" in stdout.getvalue()


@pytest.mark.django_db
def test_merge_renames_former_commune_of_restored_commune(dept_39, mvt_file):
    baker.make(
        models.Commune,
        insee="39378",
        postal="39320",
        name="Ancien Nom",
        department=dept_39,
    )
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*restoration_rows("39378", "39023", parent_name="Nouveau Nom")),
        False,
        io.StringIO(),
    )
    assert renamed == 1
    assert models.Commune.objects.get(insee="39378").name == "Nouveau Nom"


@pytest.mark.django_db
def test_merge_does_not_rename_former_commune_for_case_only(dept_39, mvt_file):
    baker.make(
        models.Commune, insee="39378", postal="39320", name="MERE", department=dept_39
    )
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*restoration_rows("39378", "39023")), False, io.StringIO()
    )
    assert renamed == 0
    assert models.Commune.objects.get(insee="39378").name == "MERE"


@pytest.mark.django_db
def test_merge_reports_projects_of_former_commune_of_restored_commune(
    dept_39, mvt_file
):
    parent = baker.make(
        models.Commune, insee="39378", postal="39320", name="Mère", department=dept_39
    )
    project = baker.make(project_models.Project, commune=parent)
    stdout = io.StringIO()
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*restoration_rows("39378", "39023")), False, stdout
    )
    project.refresh_from_db()
    assert project.commune == parent
    assert (updated, warned) == (0, 2)
    assert "1 project(s) on 39378 may be about restored commune 39023" in (
        stdout.getvalue()
    )


@pytest.mark.django_db
def test_merge_skips_restored_commune_already_present(dept_39, mvt_file):
    baker.make(
        models.Commune, insee="39378", postal="39320", name="Mère", department=dept_39
    )
    baker.make(
        models.Commune,
        insee="39023",
        postal="39190",
        name="Restaurée",
        department=dept_39,
    )
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*restoration_rows("39378", "39023")), False, io.StringIO()
    )
    assert (created, renamed, deleted, warned) == (0, 0, 0, 0)


@pytest.mark.django_db
def test_merge_warns_when_former_commune_of_restored_commune_is_missing(
    dept_39, mvt_file
):
    stdout = io.StringIO()
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*restoration_rows("39378", "39023")), False, stdout
    )
    assert (created, warned) == (0, 1)
    assert "former commune of restored commune 39023" in stdout.getvalue()


@pytest.mark.django_db
def test_merge_dry_run_does_not_create_restored_commune(dept_39, mvt_file):
    baker.make(
        models.Commune,
        insee="39378",
        postal="39320",
        name="Ancien Nom",
        department=dept_39,
    )
    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*restoration_rows("39378", "39023")), True, io.StringIO()
    )
    assert (created, renamed) == (1, 1)
    assert not models.Commune.objects.filter(insee="39023").exists()
    assert models.Commune.objects.get(insee="39378").name == "Ancien Nom"


# --- Dry run ---


@pytest.mark.django_db
def test_merge_dry_run_does_not_write(dept_39, mvt_file):
    old_commune = baker.make(
        models.Commune, insee="39023", postal="39190", department=dept_39
    )
    project = baker.make(project_models.Project, commune=old_commune)

    created, renamed, updated, deleted, warned = merge_communes(
        mvt_file(*new_commune_rows("39023", "39378")), True, io.StringIO()
    )

    project.refresh_from_db()
    assert project.commune == old_commune
    assert (created, updated, deleted, warned) == (1, 1, 1, 0)
    assert not models.Commune.objects.filter(insee="39378").exists()


# --- Management command ---


@pytest.mark.django_db
def test_mergecommunes_command_updates_project_and_prints_summary(
    capsys, dept_39, mvt_file
):
    old_commune = baker.make(
        models.Commune, insee="39023", postal="39190", department=dept_39
    )
    project = baker.make(project_models.Project, commune=old_commune)

    call_command("mergecommunes", mvt_file(*new_commune_rows("39023", "39378")))

    project.refresh_from_db()
    assert project.commune.insee == "39378"

    captured = capsys.readouterr()
    assert "Communes created:  1" in captured.out
    assert "Projects updated:  1" in captured.out
    assert "Communes deleted:  1" in captured.out
    assert "Warnings:          0" in captured.out


# --- Rest routes ---


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name", ["regions-list", "departments-list", "communes-list"]
)
def test_anonymous_user_can_access_geomatics_rest_endpoint(api_client, url_name):
    response = api_client.get(reverse(url_name))
    assert response.status_code == 200


@pytest.mark.django_db
@pytest.mark.parametrize(
    "url_name", ["regions-list", "departments-list", "communes-list"]
)
def test_logged_in_user_can_access_geomatics_rest_endpoint(api_client, url_name):
    user = baker.make(auth_models.User)
    api_client.force_authenticate(user=user)

    response = api_client.get(reverse(url_name))
    assert response.status_code == 200


# eof
