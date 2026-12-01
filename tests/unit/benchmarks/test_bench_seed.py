"""The shared schema and the deterministic seed of the admin comparison."""

from __future__ import annotations

import subprocess
import sys
from datetime import date
from pathlib import Path

import models
import seed

BENCH_DIR = Path(models.__file__).resolve().parent


def test_the_seed_rows_are_identical_on_every_run() -> None:
    """
    Scenario: the seed is identical for every contender
      Given the seed script's fixed random seed
      When  the rows of every table are generated twice
      Then  both runs hold the same row counts and the same values for the same primary keys
    """
    first = {table: list(rows) for table, rows in seed.table_rows(2000).items()}
    second = {table: list(rows) for table, rows in seed.table_rows(2000).items()}

    assert first == second
    assert {table: len(rows) for table, rows in first.items()} == {
        "warehouse": models.WAREHOUSES,
        "supplier": models.SUPPLIERS,
        "product": 2000,
        "movement": 500,
    }


def test_a_different_seed_draws_different_values() -> None:
    """
    Scenario: the random seed is what fixes the values
      Given two different seeds
      When  the product rows are generated with each
      Then  the keys, SKUs and names agree but the drawn prices differ
    """
    one = list(seed.product_rows(100, seed=1))
    two = list(seed.product_rows(100, seed=2))

    assert [row[:3] for row in one] == [row[:3] for row in two]
    assert [row[3] for row in one] != [row[3] for row in two]


def test_seeded_products_stay_inside_the_method_ranges() -> None:
    """
    Scenario: the generated values are valid rows of the schema
      Given the default seed
      When  products and movements are generated
      Then  every foreign key points at a seeded row and every date lies in the seeded window
    """
    last_day = date.fromordinal(models.FIRST_DAY.toordinal() + models.DAYS - 1)
    for pk, sku, name, price, stock, created_on, supplier, warehouse in seed.product_rows(500):
        assert sku == models.sku_for(pk)
        assert name == models.name_for(pk)
        assert 1.0 <= float(price) <= 500.0
        assert 0 <= stock <= 500
        assert models.FIRST_DAY <= date.fromisoformat(created_on) <= last_day
        assert 1 <= supplier <= models.SUPPLIERS
        assert 1 <= warehouse <= models.WAREHOUSES
    assert all(1 <= row[3] <= 500 for row in seed.movement_rows(500))


def test_product_names_carry_a_searchable_number() -> None:
    """
    Scenario: a substring of a product's number finds the product
      Given product 1234
      When  its SKU and name are derived from the primary key
      Then  both carry the zero-padded number 0001233
    """
    assert models.sku_for(1234) == "SKU-0001233"
    assert models.name_for(1234).endswith(" 0001233")
    assert models.name_for(1) == "Steel Bolt 0000000"


def test_the_declared_indexes_are_exactly_the_method_list() -> None:
    """
    Scenario: the indexes are the same for every contender
      Given the shared models
      When  their non-primary-key indexes are listed from the metadata
      Then  they are exactly models.INDEXES, including the pg_trgm index on the product name
    """
    declared = {
        index.name
        for table in models.Base.metadata.tables.values()
        for index in table.indexes
        if index.name is not None
    }

    assert declared == models.INDEXES
    assert "ix_product_name_trgm" in declared
    assert "ix_product_price" not in declared  # the "sort by an unindexed column" function


def test_the_models_import_without_any_admin() -> None:
    """
    Scenario: the schema does not depend on HyperAdmin or a contender
      Given a fresh interpreter with the benchmark directory on its path
      When  models.py is imported
      Then  no admin package has been imported
    """
    probe = (
        "import sys; import models; "
        "admins = {'hyperadmin', 'sqladmin', 'starlette_admin', 'fastadmin', 'flask_admin'}; "
        "print(sorted(admins & {m.split('.')[0] for m in sys.modules}))"
    )
    out = subprocess.run(
        [sys.executable, "-c", probe], cwd=BENCH_DIR, capture_output=True, text=True, check=True
    )

    assert out.stdout.strip() == "[]"


def test_str_of_each_model_is_its_label() -> None:
    """
    Scenario: every contender shows the same label for a related row
      Given one instance of each model
      When  it is turned into a string
      Then  the label is its name, SKU or reference
    """
    assert str(models.Warehouse(name="Warehouse 1")) == "Warehouse 1"
    assert str(models.Supplier(name="Supplier 0001")) == "Supplier 0001"
    assert str(models.Product(sku="SKU-0000000")) == "SKU-0000000"
    assert str(models.Movement(reference="MOV-0000000")) == "MOV-0000000"
