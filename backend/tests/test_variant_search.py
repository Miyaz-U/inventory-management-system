"""Variant search used by every product picker (POS, purchases, purchase orders, supplier price list).

Regression for the supplier price form crash: pressing Enter on "Cotton Kurti XL/Maroon" sent the text to the
barcode lookup as a path; the "/" made it an unknown /api path, the single-server app page answered 200 with HTML,
the client read that as an empty result and the form crashed on a null variant.
"""
from datetime import timedelta
from urllib.parse import quote

from fastapi.testclient import TestClient

import app.main as main
from app.core.config import get_settings
from app.services.queries import today_local

API = "/api/v1"


def search(client, h, q):
    r = client.get(f"{API}/variants/search", headers=h, params={"q": q, "limit": 15})
    assert r.status_code == 200, r.text
    return [v["sku"] for v in r.json()]


def test_full_label_with_size_and_colour_finds_exactly_one_variant(client, manager_h, retail):
    blue_l = next(v for v in retail["variants"] if v["size"] == "L" and v["color"] == "Blue")
    assert search(client, manager_h, "Cotton Kurta L/Blue") == [blue_l["sku"]]
    assert search(client, manager_h, "cotton kurta l blue") == [blue_l["sku"]]  # case and separators ignored


def test_single_word_searches_still_work(client, manager_h, retail):
    skus = sorted(v["sku"] for v in retail["variants"])
    assert sorted(search(client, manager_h, "Kurta")) == skus            # product name, partly
    assert sorted(search(client, manager_h, "KRT-1")) == skus            # style code
    one = retail["variants"][0]
    assert search(client, manager_h, one["sku"]) == [one["sku"]]          # SKU
    assert search(client, manager_h, one["barcode"]) == [one["sku"]]      # exact barcode
    assert sorted(search(client, manager_h, "Cotton Kurta")) == skus      # the old whole-phrase search


def test_size_and_colour_match_exactly_and_every_word_must_match(client, manager_h, retail):
    m = sorted(v["sku"] for v in retail["variants"] if v["size"] == "M")
    assert sorted(search(client, manager_h, "Kurta M")) == m             # "M" is a size, not part of a word
    assert search(client, manager_h, "Kurta Green") == []                # no such colour
    assert search(client, manager_h, "zzz nothing") == []


def test_unknown_api_paths_are_json_404_even_when_the_app_page_is_served(tmp_path, monkeypatch):
    dist = tmp_path / "dist"
    (dist / "assets").mkdir(parents=True)
    (dist / "index.html").write_text("<!doctype html><title>app</title>")
    monkeypatch.setattr(main, "get_settings", lambda: get_settings().model_copy(update={"frontend_dist": str(dist)}))
    c = TestClient(main.create_app())
    r = c.get(f"{API}/variants/barcode/{quote('Cotton Kurti XL/Maroon', safe='')}")
    assert r.status_code == 404 and r.headers["content-type"].startswith("application/json")
    assert c.get("/api/nope").status_code == 404
    page = c.get("/suppliers")                                            # browser routes still get the app page
    assert page.status_code == 200 and page.text.startswith("<!doctype html>")


def test_saved_price_is_listed_and_used_as_the_current_quotation(client, manager_h, retail):
    v = next(x for x in retail["variants"] if x["size"] == "L" and x["color"] == "Blue")
    sup = retail["suppliers"][0]
    body = {"variant_id": v["id"], "unit_price": "540", "min_order_qty": "6", "pack_size": "2",
            "valid_from": str(today_local() - timedelta(days=1))}
    r = client.post(f"{API}/suppliers/{sup['id']}/prices", headers=manager_h, json=body)
    assert r.status_code == 201, r.text
    saved = r.json()
    assert (saved["variant_id"], saved["product_id"]) == (v["id"], None)
    listed = client.get(f"{API}/suppliers/{sup['id']}/prices", headers=manager_h).json()["items"]
    assert [p["variant_id"] for p in listed] == [v["id"]]
    cmp = client.get(f"{API}/replenishment/variants/{v['id']}/suppliers", headers=manager_h).json()
    row = next(s for s in cmp["suppliers"] if s["supplier_id"] == sup["id"])
    assert row["eligible"] and row["used"]["source"] == "price_list_variant" and float(row["used"]["unit_price"]) == 540
    assert cmp["recommended"] == sup["id"]
