from datetime import date, timedelta
from decimal import Decimal

from app.db.models import Account, AccountType


def _accounts(db):
    db.add(Account(name="Conta", type=AccountType.CHECKING, balance=Decimal("2000")))
    db.add(Account(name="Poupança", type=AccountType.SAVINGS, balance=Decimal("500")))
    db.commit()


def test_plan_from_balance_skips_what_already_left(client, auth_headers, db):
    """Partindo do saldo em conta, o débito marcado como pago já saiu: não desconta de novo."""
    _accounts(db)
    target = (date.today() + timedelta(days=9)).isoformat()
    r = client.post(
        "/plans",
        json={
            "name": "Dezembro",
            "base_mode": "balance",
            "target_date": target,
            "keep_amount": 100,
        },
        headers=auth_headers,
    )
    assert r.status_code == 201
    plan = r.json()
    assert plan["base"] == 2500

    pid = plan["id"]
    client.post(
        f"/plans/{pid}/items",
        json={"kind": "out", "name": "Aluguel", "description": "Casa", "amount": 1200},
        headers=auth_headers,
    )
    client.post(
        f"/plans/{pid}/items",
        json={"kind": "in", "name": "Freela", "amount": 300},
        headers=auth_headers,
    )
    plan = client.post(
        f"/plans/{pid}/items",
        json={"kind": "out", "name": "Luz", "amount": 200, "done": True},
        headers=auth_headers,
    ).json()

    assert plan["outgoing"] == 1200  # a luz já saiu do saldo
    assert plan["outgoing_done"] == 200
    assert plan["result"] == 2500 + 300 - 1200
    assert plan["free"] == 1600 - 100
    assert plan["days"] == 10
    assert plan["per_day"] == 150
    luz = next(i for i in plan["items"] if i["name"] == "Luz")
    assert luz["counted"] is False


def test_custom_base_counts_everything_and_tracks_the_lowest_point(client, auth_headers, db):
    _accounts(db)
    pid = client.post(
        "/plans",
        json={"name": "Viagem", "base_mode": "custom", "base_amount": 1000},
        headers=auth_headers,
    ).json()["id"]
    today = date.today()
    for body in (
        {
            "kind": "out",
            "name": "Hotel",
            "amount": 900,
            "due_date": (today + timedelta(days=2)).isoformat(),
        },
        {
            "kind": "out",
            "name": "Passeio",
            "amount": 300,
            "due_date": (today + timedelta(days=3)).isoformat(),
        },
        {
            "kind": "in",
            "name": "Reembolso",
            "amount": 500,
            "due_date": (today + timedelta(days=5)).isoformat(),
        },
    ):
        plan = client.post(f"/plans/{pid}/items", json=body, headers=auth_headers).json()
    item = next(i for i in plan["items"] if i["name"] == "Hotel")
    plan = client.patch(
        f"/plans/{pid}/items/{item['id']}", json={"done": True}, headers=auth_headers
    ).json()

    assert plan["base"] == 1000 and plan["live"] is False
    assert plan["result"] == 1000 - 900 - 300 + 500  # com valor escolhido, pago também conta
    assert plan["lowest"] == -200
    assert plan["lowest_on"] == (today + timedelta(days=3)).isoformat()

    # Valor personalizado precisa de valor
    r = client.post("/plans", json={"name": "X", "base_mode": "custom"}, headers=auth_headers)
    assert r.status_code == 422


def test_duplicate_delete_and_import_forecast(client, auth_headers, db):
    _accounts(db)
    pid = client.post("/plans", json={"name": "Base"}, headers=auth_headers).json()["id"]
    client.post(
        f"/plans/{pid}/items",
        json={"name": "Mercado", "amount": 400, "done": True},
        headers=auth_headers,
    )

    copy = client.post(f"/plans/{pid}/duplicate", headers=auth_headers).json()
    assert copy["name"] == "Base (cópia)"
    assert [(i["name"], i["done"]) for i in copy["items"]] == [("Mercado", False)]

    r = client.post(f"/plans/{pid}/from-forecast", headers=auth_headers)
    assert r.status_code == 200
    # Sem histórico, a meta padrão de 20% sobre nada é zero: nada a trazer, e repetir não duplica
    again = client.post(f"/plans/{pid}/from-forecast", headers=auth_headers).json()
    assert again["added"] == 0

    item_id = copy["items"][0]["id"]
    left = client.delete(f"/plans/{copy['id']}/items/{item_id}", headers=auth_headers).json()
    assert left["items"] == []
    assert client.delete(f"/plans/{copy['id']}", headers=auth_headers).status_code == 204
    listed = client.get("/plans", headers=auth_headers).json()
    assert [p["name"] for p in listed["plans"]] == ["Base"]
    assert listed["bases"]["balance"] == 2500
