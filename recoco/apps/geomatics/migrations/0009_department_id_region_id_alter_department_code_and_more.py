# Makes `id` the primary key of Region and Department instead of `code`.
#
# Django does not update the foreign keys pointing to a changed primary key, so
# each of them is moved from `code` to `id` in SQL before the keys are swapped.
#
# This drops the "users" metrics views, which depend on one of these columns.
# Run `update_materialized_views` after migrating to rebuild them.

from django.db import migrations, models
from django.db.models import BigIntegerField, OuterRef, Subquery
from django.db.models.functions import Cast
import django.db.models.deletion


def drop_materialized_views_depending_on(cursor, table, column):
    """Look the views up in the catalog: some belong to sites or specs that no
    longer exist, but still block changes to the column."""
    cursor.execute(
        """
        SELECT DISTINCT dependent_ns.nspname, dependent_view.relname
        FROM pg_depend
        JOIN pg_rewrite ON pg_depend.objid = pg_rewrite.oid
        JOIN pg_class AS dependent_view ON pg_rewrite.ev_class = dependent_view.oid
        JOIN pg_class AS source_table ON pg_depend.refobjid = source_table.oid
        JOIN pg_namespace dependent_ns ON dependent_ns.oid = dependent_view.relnamespace
        JOIN pg_attribute
          ON pg_depend.refobjid = pg_attribute.attrelid
         AND pg_depend.refobjsubid = pg_attribute.attnum
        WHERE source_table.relname = %s
          AND pg_attribute.attname = %s
          AND dependent_view.relkind = 'm'
        """,
        [table, column],
    )
    # CASCADE and IF EXISTS: the per-site views select from the base one
    for schema, view in cursor.fetchall():
        cursor.execute(f"DROP MATERIALIZED VIEW IF EXISTS {schema}.{view} CASCADE")


# (app_label, model_name, field_name) of every reference to Department
DEPARTMENT_REFERENCES = [
    ("geomatics", "commune", "department"),
    ("addressbook", "organization", "departments"),
    ("demarches_simplifiees", "dsresource", "departments"),
    ("home", "advisoraccessrequest", "departments"),
    ("home", "userprofile", "departments"),
    ("tasks", "taskrecommendation", "departments"),
    ("resources", "resource", "departments"),
]


def get_fk_constraint_name(cursor, table, column):
    cursor.execute(
        """
        SELECT tc.constraint_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = 'FOREIGN KEY'
          AND tc.table_name = %s
          AND kcu.column_name = %s
        """,
        [table, column],
    )
    row = cursor.fetchone()
    if row is None:
        raise RuntimeError(f"No foreign key found on {table}.{column}")
    return row[0]


def drop_pattern_ops_indexes(cursor, table, column):
    """Drop the LIKE indexes Django adds on text keys: they block the change to
    bigint."""
    cursor.execute(
        "SELECT indexname, indexdef FROM pg_indexes WHERE tablename = %s", [table]
    )
    for indexname, indexdef in cursor.fetchall():
        if f"({column} varchar_pattern_ops)" in indexdef or (
            f"({column} text_pattern_ops)" in indexdef
        ):
            cursor.execute(f"DROP INDEX {indexname}")


def get_pk_constraint_name(cursor, table):
    cursor.execute(
        """
        SELECT conname FROM pg_constraint
        WHERE contype = 'p' AND conrelid = %s::regclass
        """,
        [table],
    )
    row = cursor.fetchone()
    if row is None:
        raise RuntimeError(f"No primary key found on {table}")
    return row[0]


def get_unique_constraint_on_column(cursor, table, column):
    """Return (name, [columns]) of the UNIQUE constraint on this column, or None."""
    cursor.execute(
        """
        SELECT tc.constraint_name
        FROM information_schema.table_constraints tc
        JOIN information_schema.key_column_usage kcu
          ON tc.constraint_name = kcu.constraint_name
         AND tc.table_schema = kcu.table_schema
        WHERE tc.constraint_type = 'UNIQUE'
          AND tc.table_name = %s
          AND kcu.column_name = %s
        """,
        [table, column],
    )
    row = cursor.fetchone()
    if row is None:
        return None
    name = row[0]
    cursor.execute(
        """
        SELECT column_name FROM information_schema.key_column_usage
        WHERE constraint_name = %s
        ORDER BY ordinal_position
        """,
        [name],
    )
    return name, [r[0] for r in cursor.fetchall()]


def resolve_department_reference(apps, app_label, model_name, field_name):
    """Return the (model, column) holding the key: the through model for a M2M."""
    model = apps.get_model(app_label, model_name)
    field = model._meta.get_field(field_name)
    if field.many_to_many:
        return field.remote_field.through, "department_id"
    return model, field.attname


def repoint_fk(cursor, referencing_model, column, target_model, target_table):
    """Convert a foreign key column from `code` to `id` values.

    Its UNIQUE constraint is dropped meanwhile: it is checked row by row, so a
    new id could collide with a code that is not converted yet.
    """
    table = referencing_model._meta.db_table
    constraint = get_fk_constraint_name(cursor, table, column)
    cursor.execute(f"ALTER TABLE {table} DROP CONSTRAINT {constraint}")

    unique_name = unique_columns = None
    unique = get_unique_constraint_on_column(cursor, table, column)
    if unique:
        unique_name, unique_columns = unique
        cursor.execute(f"ALTER TABLE {table} DROP CONSTRAINT {unique_name}")

    referencing_model.objects.update(
        **{
            column: Subquery(
                target_model.objects.filter(code=OuterRef(column)).values("id")[:1]
            )
        }
    )
    # ALTER TABLE is refused while the UPDATE has pending constraint checks
    cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")
    drop_pattern_ops_indexes(cursor, table, column)
    cursor.execute(
        f"ALTER TABLE {table} ALTER COLUMN {column} TYPE bigint USING {column}::bigint"
    )

    if unique_name and unique_columns:
        cols = ", ".join(unique_columns)
        cursor.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {unique_name} UNIQUE ({cols})"
        )

    cursor.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {constraint} FOREIGN KEY ({column}) "
        f"REFERENCES {target_table}(id) DEFERRABLE INITIALLY DEFERRED"
    )


def unrepoint_fk(
    cursor, referencing_model, column, target_model, target_table, code_max_length
):
    """Reverse of repoint_fk."""
    table = referencing_model._meta.db_table
    constraint = get_fk_constraint_name(cursor, table, column)
    cursor.execute(f"ALTER TABLE {table} DROP CONSTRAINT {constraint}")

    unique_name = unique_columns = None
    unique = get_unique_constraint_on_column(cursor, table, column)
    if unique:
        unique_name, unique_columns = unique
        cursor.execute(f"ALTER TABLE {table} DROP CONSTRAINT {unique_name}")

    cursor.execute(
        f"ALTER TABLE {table} ALTER COLUMN {column} "
        f"TYPE varchar({code_max_length}) USING {column}::text"
    )
    referencing_model.objects.update(
        **{
            column: Subquery(
                target_model.objects.filter(
                    id=Cast(OuterRef(column), output_field=BigIntegerField())
                ).values("code")[:1]
            )
        }
    )
    cursor.execute("SET CONSTRAINTS ALL IMMEDIATE")

    if unique_name and unique_columns:
        cols = ", ".join(unique_columns)
        cursor.execute(
            f"ALTER TABLE {table} ADD CONSTRAINT {unique_name} UNIQUE ({cols})"
        )

    cursor.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {constraint} FOREIGN KEY ({column}) "
        f"REFERENCES {target_table}(code) DEFERRABLE INITIALLY DEFERRED"
    )


def promote_id_to_pk(cursor, table):
    """Reuse the unique index on `id`: the foreign keys already depend on it."""
    old_pk = get_pk_constraint_name(cursor, table)
    cursor.execute(f"ALTER TABLE {table} DROP CONSTRAINT {old_pk}")
    cursor.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {old_pk} "
        f"PRIMARY KEY USING INDEX {table}_id_key"
    )


def demote_id_from_pk(cursor, table):
    """Reverse of promote_id_to_pk. No foreign key may still target `id`."""
    old_pk = get_pk_constraint_name(cursor, table)
    cursor.execute(f"ALTER TABLE {table} DROP CONSTRAINT {old_pk}")
    cursor.execute(
        f"ALTER TABLE {table} ADD CONSTRAINT {old_pk} "
        f"PRIMARY KEY USING INDEX {table}_code_key"
    )
    cursor.execute(f"CREATE UNIQUE INDEX {table}_id_key ON {table} (id)")


def add_surrogate_pks(apps, schema_editor):
    Region = apps.get_model("geomatics", "Region")
    Department = apps.get_model("geomatics", "Department")

    with schema_editor.connection.cursor() as cursor:
        drop_materialized_views_depending_on(
            cursor, "home_userprofile_departments", "department_id"
        )

        repoint_fk(cursor, Department, "region_id", Region, "geomatics_region")

        for app_label, model_name, field_name in DEPARTMENT_REFERENCES:
            model, column = resolve_department_reference(
                apps, app_label, model_name, field_name
            )
            repoint_fk(cursor, model, column, Department, "geomatics_department")

        promote_id_to_pk(cursor, "geomatics_region")
        promote_id_to_pk(cursor, "geomatics_department")

        # `code` is no longer a key: drop its LIKE index
        drop_pattern_ops_indexes(cursor, "geomatics_region", "code")
        drop_pattern_ops_indexes(cursor, "geomatics_department", "code")

        cursor.execute("ALTER TABLE geomatics_region ALTER COLUMN code TYPE varchar(5)")
        cursor.execute(
            "ALTER TABLE geomatics_department ALTER COLUMN code TYPE varchar(5)"
        )

        cursor.execute(
            "ALTER TABLE geomatics_region ADD CONSTRAINT geomatics_region_country_code_uniq "
            "UNIQUE (country_id, code)"
        )
        cursor.execute(
            "ALTER TABLE geomatics_department ADD CONSTRAINT geomatics_department_region_code_uniq "
            "UNIQUE (region_id, code)"
        )

        cursor.execute(
            "ALTER TABLE geomatics_region ALTER COLUMN country_id SET NOT NULL"
        )


def remove_surrogate_pks(apps, schema_editor):
    Region = apps.get_model("geomatics", "Region")
    Department = apps.get_model("geomatics", "Department")

    with schema_editor.connection.cursor() as cursor:
        drop_materialized_views_depending_on(
            cursor, "home_userprofile_departments", "department_id"
        )

        cursor.execute(
            "ALTER TABLE geomatics_region ALTER COLUMN country_id DROP NOT NULL"
        )
        cursor.execute(
            "ALTER TABLE geomatics_department DROP CONSTRAINT geomatics_department_region_code_uniq"
        )
        cursor.execute(
            "ALTER TABLE geomatics_region DROP CONSTRAINT geomatics_region_country_code_uniq"
        )

        # fails if a longer code was added since
        cursor.execute("ALTER TABLE geomatics_region ALTER COLUMN code TYPE varchar(2)")
        cursor.execute(
            "ALTER TABLE geomatics_department ALTER COLUMN code TYPE varchar(3)"
        )

        # the foreign keys need a unique `code` to point to
        cursor.execute(
            "CREATE UNIQUE INDEX geomatics_department_code_key ON geomatics_department (code)"
        )
        cursor.execute(
            "CREATE UNIQUE INDEX geomatics_region_code_key ON geomatics_region (code)"
        )

        for app_label, model_name, field_name in reversed(DEPARTMENT_REFERENCES):
            model, column = resolve_department_reference(
                apps, app_label, model_name, field_name
            )
            unrepoint_fk(cursor, model, column, Department, "geomatics_department", 3)

        unrepoint_fk(cursor, Department, "region_id", Region, "geomatics_region", 2)

        demote_id_from_pk(cursor, "geomatics_department")
        demote_id_from_pk(cursor, "geomatics_region")

        # restore the LIKE index under the name Django gave it
        for table in ("geomatics_department", "geomatics_region"):
            name = schema_editor._create_index_name(table, ["code"], suffix="_like")
            cursor.execute(f"CREATE INDEX {name} ON {table} (code varchar_pattern_ops)")


class Migration(migrations.Migration):
    dependencies = [
        ("geomatics", "0008_region_department_surrogate_id"),
        ("home", "0045_siteconfiguration_plugin_fields"),
        ("addressbook", "0013_alter_organization_name"),
        ("resources", "0033_resource_support_orga"),
        (
            "tasks",
            "0008_rename_condition_tags_taggit_taskrecommendation_condition_tags",
        ),
        ("demarches_simplifiees", "0006_delete_dsfolder"),
    ]

    operations = [
        migrations.SeparateDatabaseAndState(
            database_operations=[
                migrations.RunPython(add_surrogate_pks, remove_surrogate_pks),
            ],
            state_operations=[
                migrations.AlterField(
                    model_name="department",
                    name="code",
                    field=models.CharField(max_length=5),
                ),
                migrations.AlterField(
                    model_name="region",
                    name="code",
                    field=models.CharField(max_length=5),
                ),
                migrations.AlterField(
                    model_name="department",
                    name="id",
                    field=models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                migrations.AlterField(
                    model_name="region",
                    name="id",
                    field=models.BigAutoField(
                        auto_created=True,
                        primary_key=True,
                        serialize=False,
                        verbose_name="ID",
                    ),
                ),
                migrations.AlterField(
                    model_name="region",
                    name="country",
                    field=models.ForeignKey(
                        on_delete=django.db.models.deletion.PROTECT,
                        related_name="regions",
                        to="geomatics.country",
                    ),
                ),
                migrations.AlterUniqueTogether(
                    name="department",
                    unique_together={("region", "code")},
                ),
                migrations.AlterUniqueTogether(
                    name="region",
                    unique_together={("country", "code")},
                ),
            ],
        ),
    ]
