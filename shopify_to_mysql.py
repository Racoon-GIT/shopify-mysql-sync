#!/usr/bin/env python3
# shopify_to_mysql.py
"""
Sincronizzazione prodotti Shopify -> MySQL via GraphQL.

Funzionalità:
- Recupera tutti i prodotti attivi da Shopify (filtrati per tag specifici)
- Usa GraphQL per efficienza (prodotti + varianti + metafield in una chiamata)
- Sincronizza varianti su tabella MySQL online_products
- Traccia storico variazioni prezzi su price_history
- Rimuove varianti non più presenti su Shopify
- Sincronizza metafield prodotto (inclusi Google Shopping)
- Sincronizza immagini prodotto (JSON)
- Sincronizza body HTML
- Scrive gli accessori su online_accessories (dopo le scarpe, transazione propria)

Ottimizzazione rispetto a REST:
- REST: ~9000+ chiamate API (1 per prodotto metafield + 1 per variante metafield)
- GraphQL: ~75 chiamate (10 prodotti per pagina con tutto incluso, rispetta limite 1000 punti)
"""

import re
import sys
from collections import Counter
from decimal import Decimal
from typing import Dict, Any, List, Optional

from src.config import Config, ACCESSORY_FAMILIES, VALID_TAGS, log
from src.shopify_client import ShopifyClient
from src.db import Database


def sanitize_html(html: Optional[str]) -> Optional[str]:
    """
    Sanifica contenuto HTML rimuovendo BOM e caratteri problematici.

    Args:
        html: Contenuto HTML da sanificare

    Returns:
        str | None: HTML sanificato o None
    """
    if html is None:
        return None

    # Rimuove BOM UTF-8 (byte order mark)
    html = html.replace('\ufeff', '')

    # Rimuove anche la versione byte del BOM se presente come stringa
    if html.startswith('\xef\xbb\xbf'):
        html = html[3:]

    return html


def is_shoe(product: dict, valid_tags: set) -> bool:
    """
    Verifica se il prodotto è una calzatura in base ai tag.

    Args:
        product: Dati prodotto Shopify (normalizzato da GraphQL)
        valid_tags: Set di tag validi

    Returns:
        bool: True se il prodotto ha almeno un tag valido
    """
    tags_raw = product.get("tags", "")
    tags = [t.strip().lower() for t in tags_raw.split(",")]
    return any(tag in valid_tags for tag in tags)


def accessory_family(product: dict) -> Optional[str]:
    """
    Famiglia dell'accessorio in base al productType, indipendente da is_shoe.

    Args:
        product: Dati prodotto Shopify (normalizzato da GraphQL)

    Returns:
        str | None: chiave di ACCESSORY_FAMILIES; None se non e' un accessorio
        o se il titolo contiene "outlet"
    """
    if "outlet" in (product.get("title") or "").lower():
        return None
    product_type = (product.get("product_type") or "").lower()
    for family, keywords in ACCESSORY_FAMILIES.items():
        if any(re.search(rf"\b{keyword}", product_type) for keyword in keywords):
            return family
    return None


def build_accessory_rows(product: dict, family: str, collections: str) -> List[Dict[str, Any]]:
    """
    Righe online_accessories (chiavi = nomi colonna) per le varianti di un prodotto.
    I prezzi restano grezzi: li converte `sync_accessories`, dentro il suo try.
    """
    body_html = sanitize_html(product.get("body_html"))
    images = ShopifyClient.build_images_json(product)
    return [
        {
            "Variant_id": variant["id"],
            "Family": family,
            "Variant_Title": variant.get("title", ""),
            "SKU": variant.get("sku", ""),
            "Barcode": variant.get("barcode", ""),
            "Product_id": product["id"],
            "Product_title": product.get("title", ""),
            "Product_handle": product.get("handle", ""),
            "Vendor": product.get("vendor", ""),
            "Product_Type": product.get("product_type"),
            "Price": variant.get("price"),
            "Compare_AT_Price": variant.get("compare_at_price"),
            "Stock_Magazzino": variant.get("stock_for_location"),
            "Inventory_Policy": variant.get("inventory_policy"),
            "Tags": product.get("tags", ""),
            "Collections": collections,
            "Body_HTML": body_html,
            "Product_Images": images,
        }
        for variant in product.get("variants", [])
    ]


def sync_accessories(
    db: Database,
    rows: Dict[int, Dict[str, Any]],
    collect_error: Optional[Exception] = None
) -> None:
    """
    Scrive online_accessories in una transazione propria, dopo il commit delle
    scarpe. Non solleva mai: un errore qui non cambia l'esito del run.

    Args:
        db: Database connesso, senza transazioni scarpe in sospeso
        rows: variant_id -> riga, tutti gli accessori visti in questo run
        collect_error: primo errore avuto raccogliendoli; con un insieme
            parziale non si scrive e non si cancella nulla
    """
    try:
        if collect_error:
            raise collect_error
        if not rows:
            log("❌ ERROR accessori: nessun accessorio trovato in questo run, "
                "online_accessories non modificata")
            return

        existing_ids = db.get_accessory_variant_ids()
        for row in rows.values():
            db.upsert_accessory({
                **row,
                "Price": Decimal(row["Price"] or "0"),
                "Compare_AT_Price": Decimal(row["Compare_AT_Price"] or "0"),
            })
        removed = db.delete_accessory_variants(existing_ids - rows.keys())
        db.commit()

        per_family = Counter(row["Family"] for row in rows.values())
        log(
            f"✅ Accessori: {len({row['Product_id'] for row in rows.values()})} prodotti, "
            f"{len(rows)} varianti | ➕ {len(rows.keys() - existing_ids)} insert | "
            f"↺ {len(rows.keys() & existing_ids)} update | 🗑️  {removed} rimosse | "
            + ", ".join(f"{family} {per_family[family]}" for family in ACCESSORY_FAMILIES)
        )
    except Exception as exc:
        try:
            db.connection.rollback()
        except Exception:
            pass  # connessione persa: il server ha gia' scartato la transazione
        detail = " ".join(str(exc).split())
        log(f"❌ ERROR accessori: scrittura fallita, online_products non toccata — "
            f"{type(exc).__name__}: {detail}")


def sync_products_graphql(config: Config, client: ShopifyClient, db: Database) -> None:
    """
    Esegue la sincronizzazione completa dei prodotti usando GraphQL.
    Molto più efficiente di REST perché recupera tutto in una query.

    Args:
        config: Configurazione
        client: Client Shopify
        db: Connessione database
    """
    # Inizializza tabelle
    db.init_sync_tables()

    # Recupera varianti esistenti
    existing_ids = db.get_existing_variant_ids()

    # Costruisce mappa collezioni (ancora via REST, ma sono poche chiamate)
    collection_map = client.build_product_collections_map()

    # Contatori
    product_count = 0
    tot_ins = 0
    tot_upd = 0
    seen_ids = set()
    accessory_rows: Dict[int, Dict[str, Any]] = {}
    accessory_error: Optional[Exception] = None

    log("🚀 Avvio sincronizzazione via GraphQL...")
    log("📡 Recupero prodotti con varianti, metafield e inventory inclusi...")

    # Usa GraphQL per recuperare tutto in una volta
    # La location "Magazzino" è gestita direttamente nella query GraphQL
    for product in client.get_products_graphql(status="active", location_name="Magazzino"):
        # Accessori: raccolti qui (indipendentemente da is_shoe), scritti a fine run
        try:
            family = accessory_family(product)
            if family:
                collections = ", ".join(collection_map.get(product["id"], []))
                for row in build_accessory_rows(product, family, collections):
                    accessory_rows[row["Variant_id"]] = row
        except Exception as exc:
            accessory_error = accessory_error or exc

        # Filtro per tag
        if not is_shoe(product, VALID_TAGS):
            continue

        product_id = product["id"]
        tags_string = product.get("tags", "")
        collections = ", ".join(collection_map.get(product_id, []))

        # Body HTML del prodotto (sanificato per rimuovere BOM)
        body_html = sanitize_html(product.get("body_html"))

        # Immagini prodotto (JSON) - usa il metodo esistente
        product_images_json = ShopifyClient.build_images_json(product)

        # Metafield prodotto (già inclusi nella risposta GraphQL)
        raw_product_mf = product.get("metafields", {})
        product_mf = ShopifyClient.extract_product_metafields(raw_product_mf)

        ins_count = 0
        upd_count = 0

        for variant in product.get("variants", []):
            vid = variant["id"]
            seen_ids.add(vid)

            price = Decimal(variant["price"] or "0")
            compare = Decimal(variant["compare_at_price"] or "0")

            # Stock Magazzino (già incluso nella risposta GraphQL)
            inventory_item_id = variant.get("inventory_item_id", 0)
            stock_magazzino = variant.get("stock_for_location")

            # Verifica se esiste e se i prezzi sono cambiati
            existing = db.get_variant_prices(vid)
            if existing:
                old_price, old_cmp = existing
                if old_price != price or old_cmp != compare:
                    db.insert_price_history(vid, old_price, price, old_cmp, compare)
                upd_count += 1
            else:
                ins_count += 1

            # Upsert con tutti i campi
            db.upsert_product(
                variant_id=vid,
                variant_title=variant.get("title", ""),
                sku=variant.get("sku", ""),
                barcode=variant.get("barcode", ""),
                product_id=product_id,
                product_title=product.get("title", ""),
                product_handle=product.get("handle", ""),
                vendor=product.get("vendor", ""),
                product_type=product.get("product_type"),
                price=price,
                compare_at_price=compare,
                inventory_item_id=inventory_item_id,
                stock_magazzino=stock_magazzino,
                tags=tags_string,
                collections=collections,
                # Nuovi campi
                body_html=body_html,
                product_images=product_images_json,
                # Metafield Prodotto
                mf_customization_description=product_mf.get("customization_description"),
                mf_shoe_details=product_mf.get("shoe_details"),
                mf_customization_details=product_mf.get("customization_details"),
                mf_o_description=product_mf.get("o_description"),
                mf_handling=product_mf.get("handling"),
                mf_google_custom_product=product_mf.get("google_custom_product"),
                # Metafield Google Shopping (a livello prodotto, applicati a tutte le varianti)
                mf_google_age_group=product_mf.get("google_age_group"),
                mf_google_condition=product_mf.get("google_condition"),
                mf_google_gender=product_mf.get("google_gender"),
                mf_google_mpn=product_mf.get("google_mpn"),
                mf_google_custom_label_0=product_mf.get("google_custom_label_0"),
                mf_google_custom_label_1=product_mf.get("google_custom_label_1"),
                mf_google_custom_label_2=product_mf.get("google_custom_label_2"),
                mf_google_custom_label_3=product_mf.get("google_custom_label_3"),
                mf_google_custom_label_4=product_mf.get("google_custom_label_4"),
                mf_google_size_system=product_mf.get("google_size_system"),
                mf_google_size_type=product_mf.get("google_size_type"),
                # Campi Google Merchant Center
                mf_google_color=product_mf.get("google_color"),
                mf_google_size=product_mf.get("google_size"),
                mf_google_material=product_mf.get("google_material"),
                mf_google_product_category=product_mf.get("google_product_category"),
            )

        # Commit per prodotto
        db.commit()
        tot_ins += ins_count
        tot_upd += upd_count

        # Log periodico
        product_count += 1
        if config.debug and product_count % 50 == 0:
            log(f"[Prodotti elaborati: {product_count}] ➕ Insert: {tot_ins} | ↺ Update: {tot_upd}")

    log(f"📦 Elaborati {product_count} prodotti filtrati")

    # Rimozione varianti scomparse
    to_delete = existing_ids - seen_ids
    if to_delete:
        deleted = db.delete_variants(to_delete)
        log(f"🗑️  Rimossi {deleted} varianti non più su Shopify")

    db.commit()
    log(f"✅ Sync completato. ➕ {tot_ins} insert | ↺ {tot_upd} update | Totale attuale: {len(seen_ids)}")

    sync_accessories(db, accessory_rows, accessory_error)


def main() -> None:
    """Entry point principale."""
    try:
        # Carica configurazione (product_ids non richiesto per sync)
        config = Config.from_env(require_product_ids=False)

        # Inizializza client e database
        client = ShopifyClient(config)

        with Database(config) as db:
            # Usa GraphQL per efficienza massima
            sync_products_graphql(config, client, db)

    except Exception as exc:
        log(f"❌ Errore fatale: {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
