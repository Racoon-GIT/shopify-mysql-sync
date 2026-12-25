"""
Test per la scrittura degli accessori sulla tabella `online_accessories`
(piano Feed-Exporter/docs/accessori-feed-plan.md, step 2).

Nessun DB e nessuna chiamata a Shopify: la classe `Database` vera gira sopra un
MySQL finto in memoria con commit/rollback, cosi' si vede cosa resta scritto.
Le attese sono letterali.
"""

import copy
import re
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock

import mysql.connector
import pytest

import shopify_to_mysql
from shopify_to_mysql import accessory_family
from src.config import ACCESSORY_FAMILIES
from src.db import Database
from src.shopify_client import ShopifyClient


# --- MySQL finto ----------------------------------------------------------------

class FakeCursor:
    def __init__(self, server):
        self.server = server
        self.rows = []
        self.rowcount = 0

    def execute(self, sql, params=()):
        server = self.server
        statement = " ".join(sql.split())
        server.statements.append((statement, params))
        if server.fail_when:
            server.fail_when(statement, params)
        for table in server.missing:
            if re.search(rf"\b{table}\b", statement):
                raise mysql.connector.errors.ProgrammingError(
                    msg=f"Table 'racoon.{table}' doesn't exist", errno=1146
                )
        self.rows = []
        data = server.working
        if statement.startswith("INSERT INTO price_history"):
            data["price_history"].append(params)
        elif statement.startswith("INSERT INTO"):
            match = re.match(r"INSERT INTO (\w+) \((.*?)\) VALUES", statement)
            columns = [c.strip() for c in match.group(2).split(",")]
            assert len(columns) == len(params)
            data[match.group(1)][params[0]] = dict(zip(columns, params))
        elif statement.startswith("SELECT Variant_id FROM"):
            self.rows = [(vid,) for vid in data[statement.split()[-1]]]
        elif statement.startswith("SELECT Price"):
            row = data["online_products"].get(params[0])
            self.rows = [(row["Price"], row["Compare_AT_Price"])] if row else []
        elif statement.startswith("DELETE FROM"):
            table = statement.split()[2]
            self.rowcount = sum(data[table].pop(vid, None) is not None for vid in params)
        elif "information_schema" in statement:
            self.rows = [(1,)]

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None

    def close(self):
        pass


class FakeServer:
    """Connessione + stato: `committed` e' cio' che sopravvive."""

    def __init__(self, products=(), accessories=()):
        self.committed = {
            "online_products": {v: {"Variant_id": v, "Price": Decimal("1"),
                                    "Compare_AT_Price": Decimal("0")} for v in products},
            "online_accessories": {v: {"Variant_id": v} for v in accessories},
            "price_history": [],
        }
        self.working = copy.deepcopy(self.committed)
        self.statements = []
        self.missing = set()
        self.fail_when = None
        self.rollbacks = 0
        self.rollback_error = None

    def cursor(self):
        return FakeCursor(self)

    def commit(self):
        self.committed = copy.deepcopy(self.working)

    def rollback(self):
        self.rollbacks += 1
        if self.rollback_error:
            raise self.rollback_error
        self.working = copy.deepcopy(self.committed)

    def close(self):
        pass


def _database(server) -> Database:
    db = Database(MagicMock())
    db._connection = server
    db._cursor = server.cursor()
    return db


# --- Prodotti -------------------------------------------------------------------

def _variant(vid, **over):
    variant = {
        "id": vid,
        "title": "Default Title",
        "sku": f"SKU-{vid}",
        "barcode": "",
        "price": "8.00",
        "compare_at_price": "0",
        "inventory_item_id": 1,
        "stock_for_location": 3,
        "inventory_policy": "DENY",
    }
    variant.update(over)
    return variant


def _product(pid, product_type, variants, **over):
    product = {
        "id": pid,
        "title": f"Prodotto {pid}",
        "handle": f"p-{pid}",
        "vendor": "Racoon-LAB",
        "product_type": product_type,
        "tags": "accessori",
        "body_html": "\ufeff<p>x</p>",
        "images": [],
        "image": None,
        "metafields": {},
        "variants": variants,
    }
    product.update(over)
    return product


SHOE = _product(1, "Samba", [_variant(10, price="99.00")], tags="sneakers personalizzate")
SOCK = _product(2, "Calzino Spugna Nike", [_variant(20), _variant(21)],
                tags="Calzini in spugna, Sneakers Personalizzate")
BEANIE = _product(3, "Berretti", [_variant(30)])
LACES = _product(4, "Stringhe per scarpe", [_variant(40)])
CATALOGUE = [SHOE, SOCK, BEANIE, LACES]


def _run(server, products=CATALOGUE, collections=None):
    client = MagicMock()
    client.build_product_collections_map.return_value = collections or {}
    client.get_products_graphql.return_value = iter(products)
    shopify_to_mysql.sync_products_graphql(MagicMock(debug=False), client, _database(server))
    return client


def _errors(capsys):
    return [line for line in capsys.readouterr().out.splitlines() if "ERROR" in line]


# --- Famiglia -------------------------------------------------------------------

@pytest.mark.parametrize("product_type, family", [
    ("Calzino Spugna Nike", "calzini"),
    ("Calze corte", "calzini"),
    ("Berretti", "cappellini"),
    ("Berretto", "cappellini"),
    ("Cappellino", "cappellini"),
    ("Cuffie", "cappellini"),
    ("Charm Bambolina", "charms"),
    ("Ciondolo", "charms"),
    ("Stringhe per scarpe", "lacci"),
    ("Lacci", "lacci"),
    ("Portachiavi", "portachiavi"),
    ("CALZINO SPUGNA NIKE", "calzini"),
])
def test_family_of_accessory_types(product_type, family):
    assert accessory_family({"product_type": product_type, "title": "X"}) == family


# Tutti i productType scarpa di Feed-Exporter/config/product_type_mapping.json,
# piu' quelli dei test e le trappole di sottostringa.
SHOE_TYPES = [
    "101 6 Occhielli", "1460 8 Occhielli", "Air Force 1", "Air Jordan Mid", "All Star Alte",
    "All Star Basse", "All Star Cribster", "All Star Lugged Tela", "All Star Move Alte",
    "All Star Platform Alte", "All Star Platform Alte in Pelle", "All Star Platform Basse",
    "All Star Platform Layer Alte", "All Star Platform Layer Basse", "All Star Pro Leather High",
    "All Star Pro Leather Low", "Allington Heights", "Arizona", "Arizona Eva", "B.Elite",
    "Beatles", "Boot Premium 6-Inch", "Boston", "Campus", "Chelsea Neumel Platform",
    "Classic Mini II", "Classic Platform", "Cotu Classic", "Court", "Court Borought",
    "Court Vision", "Game L High Melody", "Game L High Waxed", "Game L Low Waxed", "Game Mid",
    "Game P", "Gazelle", "Gazelle Bold", "Gizeh", "Grand Court", "Jadon", "Knu Stack", "Madrid",
    "Magic Basket", "Magic Basket Low Icona", "Mayari", "Old Skool", "Old Skool platform",
    "Papillio Arizona", "Run Star Hike Alte", "Run Star Hike Basse", "Samba",
    "Sandalo 2 Cinturini AR", "Scarpe", "Sinclair", "Sk8-Hi", "Sk8-Hi Platform", "Slip-On",
    "Stan Smith", "Stone Street 6 Waterproof", "Superstar", "Ultra Mini Classic",
    "Ultra Mini Platform", "Ward Hi Top", "ward platform", "Winner", "Yara", "Shoes", "Sneakers",
    "Calzature", "Stringate", "Scarpe allacciate", "Sneakers slacciate", "Scappellate",
]


@pytest.mark.parametrize("product_type", SHOE_TYPES)
def test_shoe_types_are_not_accessories(product_type):
    assert accessory_family({"product_type": product_type, "title": "X"}) is None


@pytest.mark.parametrize("product_type", [
    "Gift Card", "Buono Regalo", "Pacco Regalo", "Felpa", "T-shirt", "", None,
])
def test_other_products_are_not_accessories(product_type):
    assert accessory_family({"product_type": product_type, "title": "X"}) is None


@pytest.mark.parametrize("title", ["Berretto OUTLET", "outlet - Berretto"])
def test_outlet_title_is_excluded(title):
    assert accessory_family({"product_type": "Berretti", "title": title}) is None


def test_family_map_is_the_approved_one():
    assert ACCESSORY_FAMILIES == {
        "calzini": ("calzin", "calze"),
        "cappellini": ("berrett", "cappell", "cuffi"),
        "charms": ("charm", "ciondol"),
        "lacci": ("stringhe", "lacci"),
        "portachiavi": ("portachiav",),
    }


# --- Scrittura ------------------------------------------------------------------

def test_sock_with_shoe_tag_goes_to_both_tables():
    server = FakeServer()
    _run(server)
    assert set(server.committed["online_products"]) == {10, 20, 21}
    assert set(server.committed["online_accessories"]) == {20, 21, 30, 40}


def test_written_row_values():
    server = FakeServer()
    product = _product(
        5, "Charm Bambolina",
        [_variant(50, barcode="123", price="12.50", compare_at_price="15.00",
                  inventory_policy="CONTINUE", stock_for_location=None)],
        tags="a, b", images=[{"id": 9, "position": 1, "src": "https://img/1.jpg"}],
    )
    _run(server, [product], collections={5: ["Uno", "Due"]})
    row = server.committed["online_accessories"][50]
    images = row.pop("Product_Images")
    assert "https://img/1.jpg" in images
    assert row == {
        "Variant_id": 50,
        "Family": "charms",
        "Variant_Title": "Default Title",
        "SKU": "SKU-50",
        "Barcode": "123",
        "Product_id": 5,
        "Product_title": "Prodotto 5",
        "Product_handle": "p-5",
        "Vendor": "Racoon-LAB",
        "Product_Type": "Charm Bambolina",
        "Price": Decimal("12.50"),
        "Compare_AT_Price": Decimal("15.00"),
        "Stock_Magazzino": None,
        "Inventory_Policy": "CONTINUE",
        "Tags": "a, b",
        "Collections": "Uno, Due",
        "Body_HTML": "<p>x</p>",
    }


def test_zero_stock_stays_zero():
    server = FakeServer()
    _run(server, [_product(5, "Lacci", [_variant(50, stock_for_location=0)])])
    assert server.committed["online_accessories"][50]["Stock_Magazzino"] == 0


def test_upsert_refreshes_synced_at_and_is_parametrised():
    server = FakeServer()
    _run(server, [LACES])
    [(sql, params)] = [s for s in server.statements if s[0].startswith("INSERT INTO online_accessories")]
    update_clause = sql.split("ON DUPLICATE KEY UPDATE")[1]
    assert "Synced_At=CURRENT_TIMESTAMP" in update_clause
    assert "SKU-40" not in sql and "SKU-40" in params


def test_written_columns_match_the_sql_file():
    ddl = (Path(__file__).parent / "sql" / "online_accessories.sql").read_text()
    declared = re.findall(r"^    (\w+)\s+(?:BIGINT|VARCHAR|TEXT|LONGTEXT|DECIMAL|INT|JSON|TIMESTAMP)", ddl, re.M)
    assert declared == list(Database.ACCESSORY_COLUMNS) + ["Synced_At"]


def test_no_ddl_touches_the_accessory_table():
    server = FakeServer()
    _run(server)
    ddl = [s for s, _ in server.statements
           if "online_accessories" in s and re.match(r"(CREATE|ALTER|DROP|TRUNCATE)\b", s)]
    assert ddl == []


def test_vanished_variant_is_deleted_from_accessories_only():
    server = FakeServer(products=[99], accessories=[30, 77])
    _run(server, [SHOE, BEANIE])
    assert set(server.committed["online_accessories"]) == {30}
    deletes = [(s.split()[2], p) for s, p in server.statements if s.startswith("DELETE")]
    assert deletes == [("online_products", (99,)), ("online_accessories", (77,))]


def test_zero_accessories_deletes_nothing_and_logs_error(capsys):
    server = FakeServer(accessories=[30, 77])
    _run(server, [SHOE])
    assert set(server.committed["online_accessories"]) == {30, 77}
    assert set(server.committed["online_products"]) == {10}
    [line] = _errors(capsys)
    assert "nessun accessorio" in line


def test_final_log_line(capsys):
    server = FakeServer(accessories=[30, 77, 78])
    _run(server)
    [line] = [l for l in capsys.readouterr().out.splitlines() if "Accessori" in l]
    assert line.split("] ", 1)[1] == (
        "✅ Accessori: 3 prodotti, 4 varianti | ➕ 3 insert | ↺ 1 update | 🗑️  2 rimosse | "
        "calzini 2, cappellini 1, charms 0, lacci 1, portachiavi 0"
    )


# --- Isolamento dagli errori ----------------------------------------------------

SHOES_COMMITTED = {10, 20, 21}


def _fail_on(prefix, exc, when=lambda params: True):
    def check(statement, params):
        if statement.startswith(prefix) and when(params):
            raise exc
    return check


def _assert_isolated(server, capsys, accessories_before):
    assert set(server.committed["online_products"]) == SHOES_COMMITTED
    assert set(server.committed["online_accessories"]) == accessories_before
    [line] = _errors(capsys)
    assert "online_products non toccata" in line
    return line


def test_missing_table(capsys):
    server = FakeServer(products=[99])  # scarpa sparita: la sua cancellazione deve restare
    server.missing = {"online_accessories"}
    _run(server)
    assert "doesn't exist" in _assert_isolated(server, capsys, set())
    assert server.rollbacks == 1


@pytest.mark.parametrize("prefix, params_match", [
    ("INSERT INTO online_accessories", lambda p: p[0] == 40),  # dopo 3 righe gia' scritte
    ("DELETE FROM online_accessories", lambda p: True),        # dopo tutti gli upsert
])
def test_failure_halfway_is_rolled_back(capsys, prefix, params_match):
    server = FakeServer(products=[99], accessories=[77])
    server.fail_when = _fail_on(prefix, mysql.connector.errors.DataError("Data too long"), params_match)
    _run(server)
    _assert_isolated(server, capsys, {77})
    # La transazione non deve restare aperta: nemmeno un commit successivo la salva.
    server.commit()
    assert set(server.committed["online_accessories"]) == {77}


def test_lost_connection_where_rollback_fails_too(capsys):
    server = FakeServer(accessories=[77])
    lost = mysql.connector.errors.OperationalError("Lost connection to MySQL server")
    server.fail_when = _fail_on("SELECT Variant_id FROM online_accessories", lost)
    server.rollback_error = mysql.connector.errors.OperationalError("MySQL Connection not available")
    _run(server)
    assert "Lost connection" in _assert_isolated(server, capsys, {77})


def test_bad_value_on_accessory_only_product(capsys):
    server = FakeServer(accessories=[77])
    bad = _product(6, "Lacci", [_variant(60, price="not-a-price")])
    _run(server, CATALOGUE + [bad])
    _assert_isolated(server, capsys, {77})


def test_error_while_collecting_writes_and_deletes_nothing(capsys):
    server = FakeServer(accessories=[30, 77])
    broken = _product(6, "Lacci", [{"title": "senza id"}])
    _run(server, [broken] + CATALOGUE)
    _assert_isolated(server, capsys, {30, 77})


def test_run_is_successful_when_accessories_fail(monkeypatch, capsys):
    server = FakeServer()
    server.missing = {"online_accessories"}
    client = MagicMock()
    client.build_product_collections_map.return_value = {}
    client.get_products_graphql.return_value = iter(CATALOGUE)
    config = MagicMock(debug=False)
    database = _database(server)
    database.connect = lambda: database
    monkeypatch.setattr(shopify_to_mysql.Config, "from_env", lambda **kw: config)
    monkeypatch.setattr(shopify_to_mysql, "ShopifyClient", MagicMock(
        return_value=client, build_images_json=ShopifyClient.build_images_json,
        extract_product_metafields=ShopifyClient.extract_product_metafields,
    ))
    monkeypatch.setattr(shopify_to_mysql, "Database", lambda cfg: database)

    shopify_to_mysql.main()  # sys.exit(1) farebbe fallire il test

    assert set(server.committed["online_products"]) == SHOES_COMMITTED
    assert "Sync completato" in capsys.readouterr().out
    assert client.get_products_graphql.call_count == 1  # nessun secondo giro


# --- inventoryPolicy ------------------------------------------------------------

def test_query_asks_for_inventory_policy():
    variants_block = ShopifyClient.GRAPHQL_PRODUCTS_QUERY.split("variants(first: 50)")[1]
    assert re.search(r"^\s*inventoryPolicy$", variants_block, re.M)


@pytest.mark.parametrize("extra, expected", [
    ({"inventoryPolicy": "CONTINUE"}, "CONTINUE"),
    ({}, None),
])
def test_normalised_variant_has_inventory_policy(extra, expected):
    node = {
        "legacyResourceId": "1",
        "variants": {"edges": [{"node": {"legacyResourceId": "2", "inventoryItem": {}, **extra}}]},
    }
    product = ShopifyClient(MagicMock())._normalize_graphql_product(node, "Magazzino")
    [variant] = product["variants"]
    assert variant["inventory_policy"] == expected
    assert variant["stock_for_location"] is None
