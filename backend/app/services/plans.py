"""Planejamento: quanto sobra de um valor depois dos débitos e créditos que o usuário lança.

  ponto de partida (saldo em conta, livre sem as faturas, ou um valor escolhido)
+ créditos que ainda vão entrar
− débitos que ainda vão sair
= sobra do plano
− quanto quer que sobre no fim
= livre para gastar (e por dia, até a data do plano)

Com o ponto de partida vindo do banco (saldo ou livre), o que já foi marcado como pago já saiu
do saldo: não é descontado de novo. Com um valor escolhido, tudo conta, pago ou não.
"""

from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import Account, Plan, PlanItem
from app.services import affordability, analytics
from app.services import cards as card_service
from app.services import cycles as cycle_service

ZERO = Decimal("0")
_CENTS = Decimal("0.01")
BASE_MODES = ("balance", "free", "custom")


def bases(db: Session, today: date) -> dict:
    """Os dois pontos de partida que vêm do banco: o saldo das contas e o livre (saldo menos as
    faturas fechadas e a do ciclo, como no "livre agora" da previsão)."""
    liquid = sum(
        (a.balance for a in db.scalars(select(Account)) if a.type in analytics.LIQUID_ACCOUNTS),
        ZERO,
    )
    cyc = cycle_service.load(db)
    key = cyc.key_of(today)
    card_list = card_service.cards(db, today, cyc)
    flow = analytics.cycle_flow(db, cyc, key, today, card_list, liquid)
    return {"balance": liquid, "free": flow["ended_with"]}


def _item(i: PlanItem, counted: bool) -> dict:
    return {
        "id": i.id,
        "kind": i.kind,
        "name": i.name,
        "description": i.description,
        "amount": i.amount,
        "due_date": i.due_date,
        "category_id": i.category_id,
        "done": i.done,
        "position": i.position,
        "counted": counted,
    }


def summary(plan: Plan, base_values: dict, today: date) -> dict:
    live = plan.base_mode != "custom"
    base = (base_values[plan.base_mode] if live else (plan.base_amount or ZERO)).quantize(_CENTS)
    items = []
    totals = {"in": ZERO, "out": ZERO, "in_done": ZERO, "out_done": ZERO}
    for i in plan.items:
        counted = not (live and i.done)
        items.append(_item(i, counted))
        if counted:
            totals[i.kind] += i.amount
        if i.done:
            totals[f"{i.kind}_done"] += i.amount
    result = base + totals["in"] - totals["out"]
    free = result - (plan.keep_amount or ZERO)

    days = None
    if plan.target_date and plan.target_date >= today:
        days = (plan.target_date - today).days + 1  # hoje conta

    # O caminho do dinheiro pelas datas: o ponto mais baixo avisa se falta antes de entrar
    running, lowest, lowest_on = base, base, None
    dated = sorted(
        (i for i in plan.items if not (live and i.done)),
        key=lambda i: (i.due_date or today, i.kind == "in"),  # no mesmo dia, sai antes de entrar
    )
    for i in dated:
        running += i.amount if i.kind == "in" else -i.amount
        if running < lowest:
            lowest, lowest_on = running, i.due_date or today

    return {
        "id": plan.id,
        "name": plan.name,
        "base_mode": plan.base_mode,
        "base_amount": plan.base_amount,
        "target_date": plan.target_date,
        "keep_amount": plan.keep_amount or ZERO,
        "notes": plan.notes,
        "created_at": plan.created_at,
        "base": base,
        "live": live,
        "incoming": totals["in"],
        "outgoing": totals["out"],
        "incoming_done": totals["in_done"],
        "outgoing_done": totals["out_done"],
        "result": result,
        "free": free,
        "days": days,
        "per_day": (free / days).quantize(_CENTS) if days else None,
        "lowest": lowest,
        "lowest_on": lowest_on,
        "items": items,
    }


def all_plans(db: Session, today: date) -> dict:
    values = bases(db, today)
    plans = db.scalars(select(Plan).order_by(Plan.created_at.desc(), Plan.id.desc()))
    return {
        "bases": values,
        "plans": [summary(p, values, today) for p in plans],
    }


def one(db: Session, plan: Plan, today: date) -> dict:
    return summary(plan, bases(db, today), today)


def _next_position(plan: Plan) -> int:
    return max((i.position for i in plan.items), default=-1) + 1


def from_forecast(db: Session, plan: Plan, today: date) -> int:
    """Traz para o plano o que a previsão do ciclo ainda espera: entradas, contas fixas,
    parcelas, dízimo, meta de guardar e (partindo do saldo) as faturas a pagar. Não repete o
    que já está no plano com o mesmo nome. Devolve quantos itens entraram."""
    f = affordability.context(db, today)["forecast"]
    rows: list[tuple[str, str, Decimal, date | None, str]] = []
    for i in f["incomes"]:
        if i["remaining"] > 0:
            rows.append(
                (
                    "in",
                    i["label"],
                    i["remaining"],
                    i["expected_date"] or i["due_date"],
                    "Entrada prevista pelo histórico",
                )
            )
    for x in f["fixed"]:
        rows.append(
            ("out", x["name"], x["amount"], x.get("due_date"), "Conta fixa que ainda não caiu")
        )
    for x in f["installments"]:
        rows.append(
            ("out", f"Parcela {x['name']}", x["amount"], None, "Parcela que entra na fatura")
        )
    if f["tithe"]["left"] > 0:
        rows.append(("out", "Dízimo", f["tithe"]["left"], None, "O que falta do dízimo no ciclo"))
    if f["savings"]["left"] > 0:
        rows.append(
            ("out", "Meta de guardar", f["savings"]["left"], None, "O que falta da meta do ciclo")
        )
    if plan.base_mode != "free":
        # O saldo em conta ainda tem o dinheiro das faturas: elas entram como débito
        cyc = cycle_service.load(db)
        for card in card_service.cards(db, today, cyc):
            for b in card["bills"]:
                if b["status"] != "paid" and b["charges"] > 0:
                    label = "aberta" if b["status"] == "open" else "fechada"
                    rows.append(
                        (
                            "out",
                            f"Fatura {card['bank']}",
                            b["charges"],
                            b["due_date"],
                            f"Fatura {label} do cartão",
                        )
                    )

    existing = {i.name.casefold() for i in plan.items}
    position = _next_position(plan)
    added = 0
    for kind, name, amount, due, description in rows:
        clean = " ".join(name.replace("*", " ").split())[:120]
        if clean.casefold() in existing:
            continue
        existing.add(clean.casefold())
        plan.items.append(
            PlanItem(
                kind=kind,
                name=clean,
                description=description,
                amount=Decimal(amount).quantize(_CENTS),
                due_date=due,
                position=position,
            )
        )
        position += 1
        added += 1
    db.commit()
    return added


def duplicate(db: Session, plan: Plan) -> Plan:
    copy = Plan(
        name=f"{plan.name} (cópia)"[:100],
        base_mode=plan.base_mode,
        base_amount=plan.base_amount,
        target_date=plan.target_date,
        keep_amount=plan.keep_amount,
        notes=plan.notes,
        items=[
            PlanItem(
                kind=i.kind,
                name=i.name,
                description=i.description,
                amount=i.amount,
                due_date=i.due_date,
                category_id=i.category_id,
                done=False,
                position=i.position,
            )
            for i in plan.items
        ],
    )
    db.add(copy)
    db.commit()
    return copy
