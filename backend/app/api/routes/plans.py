"""Planejamento: planos com ponto de partida, débitos e créditos (services/plans.py)."""

from datetime import date
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, model_validator

from app.api.deps import CurrentUser, DbSession
from app.api.numbers import plain
from app.db.models import Plan, PlanItem
from app.services import plans as plan_service

router = APIRouter(tags=["planejamento"])

BaseMode = Literal["balance", "free", "custom"]


class PlanIn(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    base_mode: BaseMode = "balance"
    base_amount: Decimal | None = Field(default=None, ge=0)
    target_date: date | None = None
    keep_amount: Decimal = Field(default=Decimal("0"), ge=0)
    notes: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _custom_needs_amount(self):
        if self.base_mode == "custom" and self.base_amount is None:
            raise ValueError("Informe o valor de partida do plano.")
        return self


class PlanPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    base_mode: BaseMode | None = None
    base_amount: Decimal | None = Field(default=None, ge=0)
    target_date: date | None = None
    keep_amount: Decimal | None = Field(default=None, ge=0)
    notes: str | None = Field(default=None, max_length=1000)


class ItemIn(BaseModel):
    kind: Literal["in", "out"] = "out"
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    amount: Decimal = Field(gt=0)
    due_date: date | None = None
    category_id: int | None = None
    done: bool = False


class ItemPatch(BaseModel):
    kind: Literal["in", "out"] | None = None
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    amount: Decimal | None = Field(default=None, gt=0)
    due_date: date | None = None
    category_id: int | None = None
    done: bool | None = None
    position: int | None = None


def _plan(db: DbSession, plan_id: int) -> Plan:
    plan = db.get(Plan, plan_id)
    if plan is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Plano não encontrado")
    return plan


def _item(plan: Plan, item_id: int) -> PlanItem:
    item = next((i for i in plan.items if i.id == item_id), None)
    if item is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Lançamento não encontrado")
    return item


def _out(db: DbSession, plan: Plan) -> dict:
    db.refresh(plan)
    return plain(plan_service.one(db, plan, date.today()))


@router.get("/plans")
def list_plans(_: CurrentUser, db: DbSession) -> dict:
    """Todos os planos, cada um com a conta feita, e os pontos de partida do banco."""
    return plain(plan_service.all_plans(db, date.today()))


@router.post("/plans", status_code=status.HTTP_201_CREATED)
def create_plan(body: PlanIn, _: CurrentUser, db: DbSession) -> dict:
    plan = Plan(**body.model_dump())
    db.add(plan)
    db.commit()
    return _out(db, plan)


@router.patch("/plans/{plan_id}")
def update_plan(plan_id: int, body: PlanPatch, _: CurrentUser, db: DbSession) -> dict:
    plan = _plan(db, plan_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        if field in ("name", "base_mode", "keep_amount") and value is None:
            continue
        setattr(plan, field, value)
    if plan.base_mode == "custom" and plan.base_amount is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Informe o valor de partida.")
    db.commit()
    return _out(db, plan)


@router.delete("/plans/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_plan(plan_id: int, _: CurrentUser, db: DbSession) -> None:
    db.delete(_plan(db, plan_id))
    db.commit()


@router.post("/plans/{plan_id}/duplicate", status_code=status.HTTP_201_CREATED)
def duplicate_plan(plan_id: int, _: CurrentUser, db: DbSession) -> dict:
    return _out(db, plan_service.duplicate(db, _plan(db, plan_id)))


@router.post("/plans/{plan_id}/from-forecast")
def import_forecast(plan_id: int, _: CurrentUser, db: DbSession) -> dict:
    """Traz o que a previsão do ciclo ainda espera (contas, parcelas, entradas, metas)."""
    plan = _plan(db, plan_id)
    added = plan_service.from_forecast(db, plan, date.today())
    return {"added": added, "plan": _out(db, plan)}


@router.post("/plans/{plan_id}/items", status_code=status.HTTP_201_CREATED)
def add_item(plan_id: int, body: ItemIn, _: CurrentUser, db: DbSession) -> dict:
    plan = _plan(db, plan_id)
    position = max((i.position for i in plan.items), default=-1) + 1
    plan.items.append(PlanItem(**body.model_dump(), position=position))
    db.commit()
    return _out(db, plan)


@router.patch("/plans/{plan_id}/items/{item_id}")
def update_item(plan_id: int, item_id: int, body: ItemPatch, _: CurrentUser, db: DbSession) -> dict:
    plan = _plan(db, plan_id)
    item = _item(plan, item_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        if field in ("kind", "name", "amount", "done", "position") and value is None:
            continue
        setattr(item, field, value)
    db.commit()
    return _out(db, plan)


@router.delete("/plans/{plan_id}/items/{item_id}")
def delete_item(plan_id: int, item_id: int, _: CurrentUser, db: DbSession) -> dict:
    plan = _plan(db, plan_id)
    plan.items.remove(_item(plan, item_id))
    db.commit()
    return _out(db, plan)
