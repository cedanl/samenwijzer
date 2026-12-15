"""Route-tests voor de scope-afbakening (publieke poorten)."""


def _instellingen_in_boom(client):
    r = client.get("/api/opleidingen")
    assert r.status_code == 200
    return {blok["instelling"] for blok in r.json()}


def test_opleidingen_boom_verbergt_out_of_scope(maak_client, conn, seed):
    seed.oer(crebo="25614", cohort="2025", instelling="curio", display="Curio")
    seed.oer(crebo="25749", cohort="2026", instelling="talland", display="Talland")
    client = maak_client(scope_actief=True)
    instellingen = _instellingen_in_boom(client)
    assert "Curio" in instellingen
    assert "Talland" not in instellingen


def test_opleidingen_boom_toont_alle_cohorten(maak_client, conn, seed):
    # Correctie 2026-12-15: de boom toont álle cohorten van een in-scope opleiding.
    seed.oer(crebo="25614", cohort="2024", instelling="curio", display="Curio")
    seed.oer(crebo="25614", cohort="2025", instelling="curio", display="Curio")
    client = maak_client(scope_actief=True)
    cohorten = set()
    for blok in client.get("/api/opleidingen").json():
        for lw in blok["leerwegen"]:
            for opl in lw["opleidingen"]:
                cohorten.update(c["cohort"] for c in opl["cohorten"])
    assert cohorten == {"2024", "2025"}


def test_opleidingen_boom_scope_uit_toont_alles(maak_client, conn, seed):
    seed.oer(crebo="25614", cohort="2025", instelling="curio", display="Curio")
    seed.oer(crebo="25749", cohort="2026", instelling="talland", display="Talland")
    client = maak_client(scope_actief=False)
    instellingen = _instellingen_in_boom(client)
    assert {"Curio", "Talland"} <= instellingen


def test_api_kies_weigert_out_of_scope_id(maak_client, conn, seed):
    out = seed.oer(crebo="25749", cohort="2026", instelling="talland", display="Talland")
    client = maak_client(scope_actief=True)
    r = client.post("/api/kies", json={"oer_ids": [out]})
    assert r.status_code == 400


def test_api_kies_scope_uit_accepteert_id(maak_client, conn, seed, stub_context):
    # Met scope uit mag het out-of-scope id door de guard; _context wordt gestubd.
    stub_context(stub_guard=False)
    out = seed.oer(crebo="25749", cohort="2026", instelling="talland", display="Talland", tekst="x")
    client = maak_client(scope_actief=False)
    r = client.post("/api/kies", json={"oer_ids": [out]})
    assert r.status_code == 200
