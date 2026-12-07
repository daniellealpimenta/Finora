from datetime import date
from decimal import Decimal

from sqlalchemy import delete, select

from app.db.models import Account, AccountType, Category, Transaction, TransactionSource
from app.services import forecast
from app.services.categories import ensure_categories

# Sem cartão com faturas: o ciclo é o mês do calendário
TODAY = date(2026, 10, 16)


def _setup(db):
    ensure_categories(db)
    cat = {c.key: c.id for c in db.scalars(select(Category))}
    checking = Account(name="Conta", type=AccountType.CHECKING, balance=Decimal("800"))
    db.add(checking)
    db.flush()
    n = 0

    def add(d, amount, key, desc):
        nonlocal n
        n += 1
        db.add(
            Transaction(
                account_id=checking.id,
                external_id=f"t{n}",
                source=TransactionSource.MANUAL,
                date=d,
                amount=Decimal(amount),
                description=desc,
                category_id=cat[key],
            )
        )

    for month in (6, 7, 8, 9):
        add(date(2026, month, 6), "1500", "transfers_in", "PIX recebido")
        add(date(2026, month, 3), "-55.90", "subscriptions", "NETFLIX")
        # Mercado varia de valor: dia a dia, não conta fixa
        add(
            date(2026, month, 15),
            f"-{ {6: 300, 7: 200, 8: 450, 9: 250}[month] }",
            "groceries",
            "MERCADO",
        )
        add(date(2026, month, 16), "-500", "donations", "IGREJA")
    for month, salary in ((7, "3000"), (8, "3100"), (9, "3900")):  # setembro com PLR
        add(date(2026, month, 28), salary, "salary", "FOLHA")
    add(date(2026, 9, 20), "37", "transfers_in", "PIX recebido")  # pequeno: não é fixo
    # Outubro até agora: Pix já caiu, Netflix já cobrou, 200 de dízimo dados
    add(date(2026, 10, 6), "1500", "transfers_in", "PIX recebido")
    add(date(2026, 10, 3), "-55.90", "subscriptions", "NETFLIX")
    add(date(2026, 10, 10), "-200", "donations", "IGREJA")
    db.commit()


def test_forecast_projects_incomes_goals_and_daily_spending(db):
    _setup(db)
    forecast.save_planning(db, {"tithe_rate": 0.1, "savings_goal": 1000, "incomes": {}})

    f = forecast.forecast(db, TODAY)

    incomes = {i["key"]: i for i in f["incomes"]}
    assert set(incomes) == {"salary", "pix recebido|1500"}
    # Mediana dos 3 ciclos anteriores: a PLR de setembro não infla a previsão
    assert incomes["salary"]["remaining"] == Decimal("3100.00")
    assert incomes["salary"]["expected_date"] == date(2026, 10, 28)
    assert incomes["pix recebido|1500"]["remaining"] == 0  # já caiu neste ciclo
    # Dízimo: 10% de (começou com + entradas do ciclo + previstas) − 200 já dados
    assert f["tithe"]["left"] == (f["tithe"]["base"] * Decimal("0.1") - 200).quantize(
        Decimal("0.01")
    )
    assert f["savings"]["left"] == Decimal("1000.00")
    # Netflix já cobrou: nada de contas fixas pendentes
    assert f["fixed"] == []
    # Dia a dia: o mercado de 300 por ciclo, nem dízimo nem Netflix
    assert f["daily_typical"] == (Decimal("900") / 92).quantize(Decimal("0.01"))
    expected_end = (
        f["available_now"]
        + f["income_left"]
        - f["tithe"]["left"]
        - f["savings"]["left"]
        - f["variable_left"]
    )
    assert f["forecast_end"] == expected_end
    # Total para o dia a dia = o que sobra depois das previsões; por dia = total ÷ dias
    assert f["spendable"] == expected_end + f["variable_left"]
    assert f["daily_allowance"] == (f["spendable"] / f["days_left"]).quantize(Decimal("0.01"))


def test_income_stops_counting_after_its_last_cycle(db):
    _setup(db)
    forecast.save_planning(
        db,
        {"tithe_rate": 0, "savings_goal": 0, "incomes": {"salary": {"until": "2026-09"}}},
    )

    f = forecast.forecast(db, TODAY)

    salary = next(i for i in f["incomes"] if i["key"] == "salary")
    assert salary["counted"] is False and salary["remaining"] == 0


def test_daily_typical_ignores_cycles_without_data(db):
    """Quem começou a usar há um ciclo não fica com o dia a dia diluído em 3 ciclos."""
    ensure_categories(db)
    groceries = db.scalar(select(Category).where(Category.key == "groceries"))
    checking = Account(name="Conta", type=AccountType.CHECKING, balance=Decimal("1000"))
    db.add(checking)
    db.flush()
    db.add(
        Transaction(
            account_id=checking.id,
            external_id="m1",
            source=TransactionSource.MANUAL,
            date=date(2026, 9, 15),
            amount=Decimal("-300"),
            description="MERCADO",
            category_id=groceries.id,
        )
    )
    db.commit()

    f = forecast.forecast(db, TODAY)

    assert f["daily_typical"] == Decimal("10.00")  # 300 em setembro (30 dias), não ÷ 92


def test_default_goal_keeps_20_percent_and_bills_before_next_income(db):
    """Sem ajuste: guarda 20% do que entra no ciclo. Sem dízimo, a doação recorrente é conta
    fixa. O dinheiro de agora precisa pagar o que vence antes da próxima entrada."""
    _setup(db)
    early = date(2026, 10, 2)
    # Começo do ciclo: nada de outubro caiu ainda
    db.execute(delete(Transaction).where(Transaction.date >= date(2026, 10, 1)))
    db.commit()

    f = forecast.forecast(db, early)

    s = f["savings"]
    assert (s["mode"], s["rate"]) == ("rate", 0.2)
    assert s["goal"] == (Decimal("0.2") * f["cycle_income"]).quantize(Decimal("0.01"))
    fixed = {x["name"]: x for x in f["fixed"]}
    assert set(fixed) == {"NETFLIX", "IGREJA"}
    assert fixed["NETFLIX"]["expected_date"] == date(2026, 10, 3)
    assert f["spendable"] == (f["available_now"] + f["income_left"] - s["left"] - f["fixed_left"])
    # Próxima entrada: o Pix de dia 6; antes dele vence só a Netflix (dia 3)
    u = f["until_income"]
    assert (u["label"], u["date"], u["days"]) == ("PIX recebido", date(2026, 10, 6), 4)
    assert u["fixed_before"] == Decimal("55.90")
    assert u["free"] == f["available_now"] - Decimal("55.90")

    # Com dízimo ligado, a doação sai das contas fixas (o dízimo já a cobre)
    forecast.save_planning(db, {"tithe_rate": 0.1, "incomes": {}})
    assert {x["name"] for x in forecast.forecast(db, early)["fixed"]} == {"NETFLIX"}


def test_old_amount_goal_is_kept(db):
    _setup(db)
    forecast.save_planning(db, {"tithe_rate": 0, "savings_goal": 700, "incomes": {}})
    s = forecast.forecast(db, TODAY)["savings"]
    assert (s["mode"], s["goal"]) == ("amount", Decimal("700.00"))


def _boundary_setup(db):
    """Ciclo do dia 11 ao dia 10. Salário e aluguel caem por volta do dia 12, mas em outubro
    os dois saíram no dia 9 e 10: ainda no ciclo de setembro."""
    from app.services import cycles

    ensure_categories(db)
    cycles.save_start_day(db, 11)
    cat = {c.key: c.id for c in db.scalars(select(Category))}
    checking = Account(name="Conta", type=AccountType.CHECKING, balance=Decimal("5000"))
    db.add(checking)
    db.flush()
    rows = []
    for month in (7, 8, 9):
        rows += [(date(2026, month, 12), "3000", "salary", "FOLHA")]
        rows += [(date(2026, month, 12), "-1000", "housing", "ALUGUEL")]
    rows += [(date(2026, 10, 9), "3000", "salary", "FOLHA")]
    rows += [(date(2026, 10, 10), "-1000", "housing", "ALUGUEL")]
    for n, (d, amount, key, desc) in enumerate(rows):
        db.add(
            Transaction(
                account_id=checking.id,
                external_id=f"b{n}",
                source=TransactionSource.MANUAL,
                date=d,
                amount=Decimal(amount),
                description=desc,
                category_id=cat[key],
            )
        )
    db.commit()


def test_income_and_bill_paid_just_before_the_cycle_are_not_counted_again(db):
    """O salário que caiu adiantado já está no livre agora: somar de novo seria contar duas
    vezes. O aluguel pago antes do ciclo também não sai de novo."""
    _boundary_setup(db)
    forecast.save_planning(db, {"tithe_rate": 0, "savings_mode": "amount", "savings_goal": 0})

    f = forecast.forecast(db, date(2026, 10, 20))

    assert f["cycle"]["key"] == "2026-10"
    salary = next(i for i in f["incomes"] if i["key"] == "salary")
    assert salary["remaining"] == 0
    assert salary["received_on"] == date(2026, 10, 9)
    assert f["income_left"] == 0
    assert f["fixed"] == []
    assert [x["name"] for x in f["fixed_paid"]] == ["ALUGUEL"]
    assert f["fixed_paid"][0]["paid_on"] == date(2026, 10, 10)


def test_next_cycle_still_expects_its_own_salary_and_bill(db):
    """No ciclo seguinte, o lançamento do dia 9/10 não serve: está a mais de 15 dias."""
    _boundary_setup(db)
    forecast.save_planning(db, {"tithe_rate": 0, "savings_mode": "amount", "savings_goal": 0})

    f = forecast.forecast(db, date(2026, 11, 11))

    salary = next(i for i in f["incomes"] if i["key"] == "salary")
    assert salary["remaining"] == Decimal("3000.00")
    assert salary["expected_date"] == date(2026, 11, 12)
    assert [x["name"] for x in f["fixed"]] == ["ALUGUEL"]


def test_marking_by_hand_and_turning_a_bill_off(db):
    _setup(db)
    forecast.save_planning(db, {"tithe_rate": 0, "savings_mode": "amount", "savings_goal": 0})
    early = date(2026, 10, 2)
    db.execute(delete(Transaction).where(Transaction.date >= date(2026, 10, 1)))
    db.commit()

    forecast.mark_done(db, "2026-10", "income:salary", True)
    forecast.mark_done(db, "2026-10", "fixed:netflix", True)
    f = forecast.forecast(db, early)
    salary = next(i for i in f["incomes"] if i["key"] == "salary")
    assert salary["remaining"] == 0 and salary["marked"] is True
    assert "NETFLIX" not in {x["name"] for x in f["fixed"]}
    assert next(x for x in f["fixed_paid"] if x["name"] == "NETFLIX")["marked"] is True

    # Desmarcar volta a contar; desligar a conta tira ela da previsão de vez
    forecast.mark_done(db, "2026-10", "fixed:netflix", False)
    forecast.save_planning(db, {**forecast.get_planning(db), "fixed": {"igreja": {"ignore": True}}})
    f = forecast.forecast(db, early)
    assert {x["name"] for x in f["fixed"]} == {"NETFLIX"}
    assert [x["name"] for x in f["fixed_ignored"]] == ["IGREJA"]


def test_saving_the_adjust_dialog_keeps_the_marks(client, auth_headers, db):
    _setup(db)
    forecast.mark_done(db, "2026-10", "fixed:netflix", True)
    r = client.put("/planning", json={"tithe_rate": 0.1, "incomes": {}}, headers=auth_headers)
    assert r.status_code == 200
    planning = forecast.get_planning(db)
    assert planning["done"] == {"2026-10": ["fixed:netflix"]}
    assert planning["tithe_rate"] == 0.1
