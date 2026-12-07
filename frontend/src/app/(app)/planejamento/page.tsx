"use client";

import {
  ArrowDownLeft,
  ArrowUpRight,
  Copy,
  Download,
  NotebookPen,
  Pencil,
  Plus,
  Trash2,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

import { Dialog } from "@/components/dialog";
import {
  Button,
  Card,
  CardTitle,
  Empty,
  ErrorNote,
  IconButton,
  Meter,
  PageHeader,
  STATUS_COLOR,
  StatusShape,
  cx,
  inputClass,
  tone,
  type Status,
} from "@/components/ui";
import { api } from "@/lib/api";
import { money, parseMoney, shortDate } from "@/lib/format";
import { usePageEnter } from "@/lib/motion";
import { notify } from "@/lib/signals";

type BaseMode = "balance" | "free" | "custom";

type PlanItem = {
  id: number;
  kind: "in" | "out";
  name: string;
  description: string | null;
  amount: number;
  due_date: string | null;
  done: boolean;
  /** Entra na conta (com ponto de partida do banco, o que já foi pago não entra de novo) */
  counted: boolean;
};

type Plan = {
  id: number;
  name: string;
  base_mode: BaseMode;
  base_amount: number | null;
  target_date: string | null;
  keep_amount: number;
  notes: string | null;
  base: number;
  /** O ponto de partida vem do banco (saldo ou livre) */
  live: boolean;
  incoming: number;
  outgoing: number;
  incoming_done: number;
  outgoing_done: number;
  result: number;
  free: number;
  days: number | null;
  per_day: number | null;
  lowest: number;
  lowest_on: string | null;
  items: PlanItem[];
};

type PlansOut = { bases: { balance: number; free: number }; plans: Plan[] };

const BASE_LABEL: Record<BaseMode, string> = {
  balance: "Saldo em conta",
  free: "Livre (sem as faturas)",
  custom: "Valor personalizado",
};

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e));
const toInput = (v: number | null | undefined) => (v ? String(v).replace(".", ",") : "");

export default function PlanejamentoPage() {
  const [data, setData] = useState<PlansOut | null>(null);
  const [selected, setSelected] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [editingPlan, setEditingPlan] = useState<Plan | "new" | null>(null);
  const [editingItem, setEditingItem] = useState<{ item: PlanItem | null; kind: "in" | "out" } | null>(null);
  const root = useRef<HTMLDivElement>(null);

  usePageEnter(root, data !== null);

  const load = useCallback(async () => {
    const out = await api<PlansOut>("/plans");
    setData(out);
    setSelected((current) =>
      current !== null && out.plans.some((p) => p.id === current) ? current : (out.plans[0]?.id ?? null),
    );
  }, []);

  useEffect(() => {
    load().catch((e) => setError(errorText(e)));
  }, [load]);

  const plan = data?.plans.find((p) => p.id === selected) ?? null;

  /** Troca o plano na lista sem recarregar tudo (as rotas devolvem o plano já recalculado). */
  const put = (next: Plan) =>
    setData((d) => (d ? { ...d, plans: d.plans.map((p) => (p.id === next.id ? next : p)) } : d));

  async function run(action: () => Promise<void>) {
    try {
      setError(null);
      await action();
    } catch (e) {
      setError(errorText(e));
    }
  }

  return (
    <div ref={root}>
      <PageHeader
        title="Planejamento"
        description="Parta do que está na conta (ou de um valor seu), lance os débitos e créditos que vêm por aí e veja quanto sobra de verdade para gastar."
        actions={
          <Button variant="primary" onClick={() => setEditingPlan("new")}>
            <Plus />
            Novo plano
          </Button>
        }
      />

      <div className="grid gap-4">
        {error && <ErrorNote>{error}</ErrorNote>}

        {data && data.plans.length === 0 && (
          <Card data-enter>
            <Empty icon={NotebookPen} color="var(--cat-food)">
              Nenhum plano ainda. Crie um para o mês, uma viagem ou uma compra grande: escolha de onde parte o dinheiro e
              lance o que vai sair e entrar.
            </Empty>
            <div className="flex justify-center pb-4">
              <Button variant="primary" onClick={() => setEditingPlan("new")}>
                <Plus />
                Criar primeiro plano
              </Button>
            </div>
          </Card>
        )}

        {data && data.plans.length > 1 && (
          <div data-enter role="tablist" aria-label="Planos" className="flex gap-2 overflow-x-auto pb-1">
            {data.plans.map((p) => (
              <button
                key={p.id}
                type="button"
                role="tab"
                aria-selected={p.id === selected}
                onClick={() => setSelected(p.id)}
                className={cx(
                  "min-h-10 shrink-0 rounded-full px-4 text-sm font-semibold transition-colors duration-[var(--dur-fast)]",
                  p.id === selected ? "bg-accent text-accent-fg" : "bg-surface-2 text-muted hover:text-foreground",
                )}
              >
                {p.name}
              </button>
            ))}
          </div>
        )}

        {data && plan && (
          <>
            <PlanSummary
              plan={plan}
              bases={data.bases}
              onEdit={() => setEditingPlan(plan)}
              onDuplicate={() =>
                run(async () => {
                  const copy = await api<Plan>(`/plans/${plan.id}/duplicate`, { method: "POST" });
                  await load();
                  setSelected(copy.id);
                  notify(`Plano duplicado: ${copy.name}.`);
                })
              }
              onDelete={() =>
                run(async () => {
                  if (!window.confirm(`Apagar o plano "${plan.name}" e todos os lançamentos dele?`)) return;
                  await api(`/plans/${plan.id}`, { method: "DELETE" });
                  setSelected(null);
                  await load();
                  notify("Plano apagado.");
                })
              }
              onBase={(mode) =>
                mode === "custom" && plan.base_amount === null
                  ? setEditingPlan(plan)
                  : run(async () =>
                      put(await api<Plan>(`/plans/${plan.id}`, { method: "PATCH", body: JSON.stringify({ base_mode: mode }) })),
                    )
              }
            />
            <ItemsCard
              plan={plan}
              onAdd={(kind) => setEditingItem({ item: null, kind })}
              onEdit={(item) => setEditingItem({ item, kind: item.kind })}
              onToggle={(item) =>
                run(async () =>
                  put(
                    await api<Plan>(`/plans/${plan.id}/items/${item.id}`, {
                      method: "PATCH",
                      body: JSON.stringify({ done: !item.done }),
                    }),
                  ),
                )
              }
              onDelete={(item) =>
                run(async () => {
                  put(await api<Plan>(`/plans/${plan.id}/items/${item.id}`, { method: "DELETE" }));
                  notify(`${item.name} saiu do plano.`);
                })
              }
              onImport={() =>
                run(async () => {
                  const out = await api<{ added: number; plan: Plan }>(`/plans/${plan.id}/from-forecast`, {
                    method: "POST",
                  });
                  put(out.plan);
                  notify(
                    out.added === 0
                      ? "Nada novo na previsão: o que ela espera já está no plano."
                      : out.added === 1
                        ? "1 lançamento trazido da previsão."
                        : `${out.added} lançamentos trazidos da previsão.`,
                  );
                })
              }
            />
          </>
        )}
      </div>

      {editingPlan && data && (
        <PlanDialog
          plan={editingPlan === "new" ? null : editingPlan}
          bases={data.bases}
          onClose={() => setEditingPlan(null)}
          onSaved={async (saved) => {
            await load();
            setSelected(saved.id);
          }}
        />
      )}
      {editingItem && plan && (
        <ItemDialog
          planId={plan.id}
          item={editingItem.item}
          kind={editingItem.kind}
          live={plan.live}
          onClose={() => setEditingItem(null)}
          onSaved={put}
        />
      )}
    </div>
  );
}

/** A conta do plano: ponto de partida, créditos, débitos, reserva e o que fica livre. */
function PlanSummary({
  plan: p,
  bases,
  onEdit,
  onDuplicate,
  onDelete,
  onBase,
}: {
  plan: Plan;
  bases: PlansOut["bases"];
  onEdit: () => void;
  onDuplicate: () => void;
  onDelete: () => void;
  onBase: (mode: BaseMode) => void;
}) {
  const free = Number(p.free);
  const lowest = Number(p.lowest);
  const status: Status = free < 0 ? "bad" : lowest < 0 ? "warn" : "ok";
  const options: [BaseMode, string][] = [
    ["balance", money(bases.balance)],
    ["free", money(bases.free)],
    ["custom", p.base_amount !== null ? money(p.base_amount) : "definir"],
  ];

  return (
    <Card data-enter>
      <CardTitle
        icon={NotebookPen}
        color="var(--cat-food)"
        hint={
          <span className="flex items-center gap-1">
            <IconButton label="Editar plano" onClick={onEdit}>
              <Pencil />
            </IconButton>
            <IconButton label="Duplicar plano" onClick={onDuplicate}>
              <Copy />
            </IconButton>
            <IconButton label="Apagar plano" onClick={onDelete} className="hover:text-negative">
              <Trash2 />
            </IconButton>
          </span>
        }
      >
        {p.name}
      </CardTitle>

      <div className="grid gap-6 md:grid-cols-[minmax(0,1fr)_minmax(0,1.1fr)]">
        <div className="grid content-start gap-4">
          <div className="grid gap-1">
            <p className="label">Livre para gastar</p>
            <p
              className={cx(
                "text-[clamp(32px,5vw,44px)] leading-tight font-display font-normal tracking-[-0.02em] tabular",
                free < 0 && "text-negative",
              )}
            >
              {money(free)}
            </p>
            <p className="text-sm text-muted tabular">
              {p.per_day !== null && p.days !== null && p.target_date
                ? `${money(Math.max(Number(p.per_day), 0))} por dia até ${shortDate(p.target_date)} (${p.days === 1 ? "1 dia" : `${p.days} dias`})`
                : "Defina uma data no plano para ver quanto dá por dia."}
            </p>
          </div>

          <fieldset className="grid gap-2">
            <legend className="label mb-1">Ponto de partida</legend>
            <div role="radiogroup" aria-label="Ponto de partida" className="grid gap-1.5">
              {options.map(([mode, value]) => (
                <button
                  key={mode}
                  type="button"
                  role="radio"
                  aria-checked={p.base_mode === mode}
                  onClick={() => onBase(mode)}
                  className={cx(
                    "flex min-h-11 items-center justify-between gap-3 rounded-control border px-3 text-left text-sm transition-colors duration-[var(--dur-fast)]",
                    p.base_mode === mode
                      ? "border-accent bg-[color-mix(in_oklab,var(--accent)_10%,transparent)] font-semibold"
                      : "border-border text-muted hover:text-foreground",
                  )}
                >
                  <span className="flex items-center gap-2">
                    <span
                      aria-hidden
                      className={cx(
                        "size-3.5 rounded-full border-2",
                        p.base_mode === mode ? "border-accent bg-accent" : "border-border",
                      )}
                    />
                    {BASE_LABEL[mode]}
                  </span>
                  <span className="tabular">{value}</span>
                </button>
              ))}
            </div>
            <p className="text-xs leading-relaxed text-muted">
              {p.base_mode === "balance" &&
                "Tudo o que está nas contas agora. As faturas do cartão ainda não saíram: lance-as como débito (ou use “Trazer da previsão”)."}
              {p.base_mode === "free" && "O saldo já sem as faturas do cartão a pagar, como o “livre agora” da Visão geral."}
              {p.base_mode === "custom" && "Um valor seu, fixo: não muda com o saldo. Pagos e não pagos contam igual."}
              {p.live && " O que você marcar como pago já saiu do saldo e não é descontado de novo."}
            </p>
          </fieldset>
        </div>

        <div className="grid content-start gap-3">
          <div className="grid gap-1" role="table" aria-label="Conta do plano">
            <Line op="" label={BASE_LABEL[p.base_mode]} value={money(p.base)} />
            <Line
              op="+"
              label="Créditos que vêm"
              note={Number(p.incoming_done) > 0 && p.live ? `${money(p.incoming_done)} já entraram (estão no saldo)` : undefined}
              value={money(p.incoming)}
              color="positive"
            />
            <Line
              op="−"
              label="Débitos que faltam"
              note={Number(p.outgoing_done) > 0 && p.live ? `${money(p.outgoing_done)} já pagos (fora da conta)` : undefined}
              value={money(p.outgoing)}
            />
            <Line op="=" label="Sobra do plano" value={money(p.result)} total color={Number(p.result) < 0 ? "negative" : undefined} />
            {Number(p.keep_amount) > 0 && (
              <>
                <Line op="−" label="Quero que sobre" note="sua reserva para o fim do plano" value={money(p.keep_amount)} />
                <Line op="=" label="Livre para gastar" value={money(p.free)} total color={free < 0 ? "negative" : "positive"} />
              </>
            )}
          </div>

          <p style={tone(STATUS_COLOR[status])} className="tint flex items-start gap-2 rounded-control px-3 py-2.5 text-sm leading-relaxed">
            <StatusShape status={status} className="mt-1" />
            <span>
              {status === "bad" &&
                `Os débitos passam do que você tem em ${money(-free)}. Corte, adie ou traga um crédito para fechar a conta.`}
              {status === "warn" &&
                `No total fecha, mas nas datas lançadas o dinheiro fica em ${money(lowest)}${p.lowest_on ? ` em ${shortDate(p.lowest_on)}` : ""}: algo vence antes de um crédito entrar.`}
              {status === "ok" &&
                (p.items.length === 0
                  ? "Lance os débitos e créditos do plano para ver a conta fechar."
                  : `A conta fecha${Number(p.keep_amount) > 0 ? ", com a sua reserva guardada" : ""}. Nas datas lançadas o dinheiro nunca fica abaixo de ${money(lowest)}.`)}
            </span>
          </p>
          {p.notes && <p className="text-sm whitespace-pre-line text-muted">{p.notes}</p>}
        </div>
      </div>
    </Card>
  );
}

function Line({
  op,
  label,
  note,
  value,
  total,
  color,
}: {
  op: string;
  label: string;
  note?: string;
  value: string;
  total?: boolean;
  color?: "positive" | "negative";
}) {
  return (
    <div
      role="row"
      className={cx(
        "grid grid-cols-[1.25rem_minmax(0,1fr)_auto] items-baseline gap-x-2 py-1.5",
        total && "mt-1 border-t border-border pt-2.5",
      )}
    >
      <span role="cell" aria-hidden className="font-display text-base font-bold text-muted">
        {op}
      </span>
      <span role="cell" className="min-w-0">
        <span className={cx("block text-sm", total && "font-semibold")}>{label}</span>
        {note && <span className="block truncate text-xs text-muted">{note}</span>}
      </span>
      <span
        role="cell"
        className={cx(
          "text-right whitespace-nowrap tabular",
          total ? "text-[17px] font-semibold" : "text-[15px] font-medium",
          color === "positive" && "text-positive",
          color === "negative" && "text-negative",
        )}
      >
        {value}
      </span>
    </div>
  );
}

/** Débitos e créditos do plano, com o "já pago" de cada um. */
function ItemsCard({
  plan,
  onAdd,
  onEdit,
  onToggle,
  onDelete,
  onImport,
}: {
  plan: Plan;
  onAdd: (kind: "in" | "out") => void;
  onEdit: (item: PlanItem) => void;
  onToggle: (item: PlanItem) => void;
  onDelete: (item: PlanItem) => void;
  onImport: () => void;
}) {
  const outs = plan.items.filter((i) => i.kind === "out");
  const ins = plan.items.filter((i) => i.kind === "in");
  const outTotal = outs.reduce((s, i) => s + Number(i.amount), 0);
  const outPaid = outs.filter((i) => i.done).reduce((s, i) => s + Number(i.amount), 0);

  return (
    <Card data-enter>
      <CardTitle
        hint={
          <span className="flex flex-wrap items-center gap-1.5">
            <Button variant="ghost" className="min-h-9 px-3 text-xs" onClick={onImport}>
              <Download />
              Trazer da previsão
            </Button>
            <Button variant="secondary" className="min-h-9 px-3 text-xs" onClick={() => onAdd("in")}>
              <ArrowDownLeft />
              Crédito
            </Button>
            <Button variant="primary" className="min-h-9 px-3 text-xs" onClick={() => onAdd("out")}>
              <ArrowUpRight />
              Débito
            </Button>
          </span>
        }
      >
        Lançamentos
      </CardTitle>

      {plan.items.length === 0 ? (
        <Empty icon={NotebookPen} color="var(--cat-food)">
          Lance o que vai sair (aluguel, fatura, presente, viagem) e o que vai entrar (salário, freela, reembolso). Ou use
          &ldquo;Trazer da previsão&rdquo; para começar com as contas fixas, parcelas e entradas que o app já conhece.
        </Empty>
      ) : (
        <div className="grid gap-6">
          {outs.length > 0 && (
            <section className="grid gap-2">
              <div className="flex flex-wrap items-baseline justify-between gap-2">
                <h3 className="text-sm font-semibold">Débitos</h3>
                <span className="text-xs text-muted tabular">
                  {money(outPaid)} pagos de {money(outTotal)}
                </span>
              </div>
              {outTotal > 0 && (
                <Meter thin value={outPaid / outTotal} color="var(--positive)" label="Quanto dos débitos já foi pago" />
              )}
              <ItemList items={outs} live={plan.live} onEdit={onEdit} onToggle={onToggle} onDelete={onDelete} />
            </section>
          )}
          {ins.length > 0 && (
            <section className="grid gap-2">
              <h3 className="text-sm font-semibold">Créditos</h3>
              <ItemList items={ins} live={plan.live} onEdit={onEdit} onToggle={onToggle} onDelete={onDelete} />
            </section>
          )}
        </div>
      )}
    </Card>
  );
}

function ItemList({
  items,
  live,
  onEdit,
  onToggle,
  onDelete,
}: {
  items: PlanItem[];
  live: boolean;
  onEdit: (item: PlanItem) => void;
  onToggle: (item: PlanItem) => void;
  onDelete: (item: PlanItem) => void;
}) {
  const sorted = [...items].sort(
    (a, b) => Number(a.done) - Number(b.done) || (a.due_date ?? "9999").localeCompare(b.due_date ?? "9999"),
  );
  return (
    <ul className="grid divide-y divide-border">
      {sorted.map((item) => {
        const doneLabel = item.kind === "out" ? "Pago" : "Recebido";
        return (
          <li key={item.id} className="flex items-center gap-3 py-2.5">
            <label className="flex min-h-11 min-w-11 cursor-pointer items-center justify-center" title={doneLabel}>
              <input
                type="checkbox"
                className="size-4.5 accent-[var(--positive)]"
                checked={item.done}
                onChange={() => onToggle(item)}
                aria-label={`${doneLabel}: ${item.name}`}
              />
            </label>
            <button type="button" onClick={() => onEdit(item)} className="min-w-0 flex-1 text-left">
              <span className={cx("block font-medium break-words", item.done && "text-muted line-through")}>{item.name}</span>
              <span className="block truncate text-xs text-muted">
                {[
                  item.due_date && `${item.kind === "out" ? "vence" : "entra"} ${shortDate(item.due_date)}`,
                  item.done && live && (item.kind === "out" ? "já saiu do saldo" : "já está no saldo"),
                  item.description,
                ]
                  .filter(Boolean)
                  .join(" · ")}
              </span>
            </button>
            <span
              className={cx(
                "text-right whitespace-nowrap tabular",
                item.kind === "in" ? "text-positive" : "",
                !item.counted && "text-muted",
              )}
            >
              {item.kind === "in" ? "+" : "−"}
              {money(item.amount)}
            </span>
            <IconButton label={`Apagar ${item.name}`} onClick={() => onDelete(item)} className="hover:text-negative">
              <Trash2 />
            </IconButton>
          </li>
        );
      })}
    </ul>
  );
}

/** Criar ou editar um plano: nome, ponto de partida, data, reserva e anotações. */
function PlanDialog({
  plan,
  bases,
  onClose,
  onSaved,
}: {
  plan: Plan | null;
  bases: PlansOut["bases"];
  onClose: () => void;
  onSaved: (plan: Plan) => void | Promise<void>;
}) {
  const [name, setName] = useState(plan?.name ?? "");
  const [mode, setMode] = useState<BaseMode>(plan?.base_mode ?? "balance");
  const [amount, setAmount] = useState(toInput(plan?.base_amount));
  const [keep, setKeep] = useState(toInput(plan?.keep_amount));
  const [target, setTarget] = useState(plan?.target_date ?? "");
  const [notes, setNotes] = useState(plan?.notes ?? "");
  const [error, setError] = useState<string | null>(null);

  return (
    <Dialog title={plan ? "Editar plano" : "Novo plano"} size="lg" onClose={onClose}>
      {(close) => (
        <form
          className="grid gap-5"
          onSubmit={async (e) => {
            e.preventDefault();
            const base = parseMoney(amount);
            const reserve = parseMoney(keep) ?? 0;
            if (!name.trim()) return setError("Dê um nome ao plano.");
            if (mode === "custom" && (base === null || Number.isNaN(base) || base < 0))
              return setError("Informe o valor de partida, como 3000 ou 3.000,00.");
            if (Number.isNaN(reserve) || reserve < 0) return setError("A reserva precisa ser um valor a partir de 0.");
            const body = JSON.stringify({
              name: name.trim(),
              base_mode: mode,
              base_amount: base,
              keep_amount: reserve,
              target_date: target || null,
              notes: notes.trim() || null,
            });
            try {
              const saved = plan
                ? await api<Plan>(`/plans/${plan.id}`, { method: "PATCH", body })
                : await api<Plan>("/plans", { method: "POST", body });
              close(async () => {
                onClose();
                await onSaved(saved);
              });
            } catch (err) {
              setError(errorText(err));
            }
          }}
        >
          <label className="grid gap-1.5">
            <span className="text-sm font-semibold">Nome</span>
            <input
              className={inputClass}
              value={name}
              maxLength={100}
              placeholder="Ex.: Dezembro, Viagem para a praia, Notebook novo"
              onChange={(e) => setName(e.target.value)}
            />
          </label>

          <fieldset className="grid gap-2">
            <legend className="mb-1 text-sm font-semibold">De onde parte o dinheiro</legend>
            {(
              [
                ["balance", money(bases.balance), "Tudo o que está nas contas agora."],
                ["free", money(bases.free), "O saldo já sem as faturas do cartão a pagar."],
                ["custom", null, "Um valor seu: o salário do mês, o que separou para a viagem."],
              ] as const
            ).map(([value, shown, help]) => (
              <label
                key={value}
                className={cx(
                  "flex cursor-pointer items-start gap-2.5 rounded-control border px-3 py-2.5 text-sm",
                  mode === value ? "border-accent" : "border-border",
                )}
              >
                <input
                  type="radio"
                  name="base"
                  className="mt-0.5 size-4 accent-[var(--accent)]"
                  checked={mode === value}
                  onChange={() => setMode(value)}
                />
                <span className="grid flex-1 gap-0.5">
                  <span className="flex flex-wrap justify-between gap-2 font-medium">
                    {BASE_LABEL[value]}
                    {shown && <span className="tabular text-muted">{shown}</span>}
                  </span>
                  <span className="text-xs text-muted">{help}</span>
                </span>
              </label>
            ))}
            {mode === "custom" && (
              <MoneyInput label="Valor de partida" value={amount} onChange={setAmount} autoFocus />
            )}
          </fieldset>

          <div className="grid gap-4 sm:grid-cols-2">
            <MoneyInput
              label="Quero que sobre"
              hint="Reserva para o fim do plano (opcional)"
              value={keep}
              onChange={setKeep}
            />
            <label className="grid gap-1.5">
              <span className="text-sm font-semibold">Até quando</span>
              <input type="date" className={inputClass} value={target} onChange={(e) => setTarget(e.target.value)} />
              <span className="text-xs text-muted">Para saber quanto dá por dia (opcional)</span>
            </label>
          </div>

          <label className="grid gap-1.5">
            <span className="text-sm font-semibold">Anotações</span>
            <textarea
              className={cx(inputClass, "min-h-20 py-2")}
              value={notes}
              maxLength={1000}
              placeholder="O objetivo do plano, combinados, lembretes…"
              onChange={(e) => setNotes(e.target.value)}
            />
          </label>

          {error && <ErrorNote>{error}</ErrorNote>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => close()}>
              Cancelar
            </Button>
            <Button type="submit" variant="primary">
              {plan ? "Salvar" : "Criar plano"}
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

/** Lançar ou editar um débito ou crédito do plano. */
function ItemDialog({
  planId,
  item,
  kind: initialKind,
  live,
  onClose,
  onSaved,
}: {
  planId: number;
  item: PlanItem | null;
  kind: "in" | "out";
  live: boolean;
  onClose: () => void;
  onSaved: (plan: Plan) => void;
}) {
  const [kind, setKind] = useState(initialKind);
  const [name, setName] = useState(item?.name ?? "");
  const [description, setDescription] = useState(item?.description ?? "");
  const [amount, setAmount] = useState(toInput(item?.amount));
  const [due, setDue] = useState(item?.due_date ?? "");
  const [done, setDone] = useState(item?.done ?? false);
  const [error, setError] = useState<string | null>(null);
  const noun = kind === "out" ? "débito" : "crédito";

  return (
    <Dialog title={item ? `Editar ${noun}` : `Novo ${noun}`} onClose={onClose}>
      {(close) => (
        <form
          className="grid gap-4"
          onSubmit={async (e) => {
            e.preventDefault();
            const value = parseMoney(amount);
            if (!name.trim()) return setError("Dê um nome ao lançamento.");
            if (value === null || Number.isNaN(value) || value <= 0)
              return setError("Informe um valor maior que zero, como 150 ou 1.200,50.");
            const body = JSON.stringify({
              kind,
              name: name.trim(),
              description: description.trim() || null,
              amount: value,
              due_date: due || null,
              done,
            });
            try {
              const saved = item
                ? await api<Plan>(`/plans/${planId}/items/${item.id}`, { method: "PATCH", body })
                : await api<Plan>(`/plans/${planId}/items`, { method: "POST", body });
              close(() => {
                onClose();
                onSaved(saved);
              });
            } catch (err) {
              setError(errorText(err));
            }
          }}
        >
          <div role="radiogroup" aria-label="Tipo" className="inline-flex w-fit rounded-control bg-surface-2 p-0.5 text-sm font-semibold">
            {(
              [
                ["out", "Débito (sai)"],
                ["in", "Crédito (entra)"],
              ] as const
            ).map(([v, label]) => (
              <button
                key={v}
                type="button"
                role="radio"
                aria-checked={kind === v}
                onClick={() => setKind(v)}
                className={cx(
                  "min-h-9 rounded-[calc(var(--radius-control)-2px)] px-3.5 transition-colors duration-[var(--dur-fast)]",
                  kind === v ? "bg-surface text-foreground" : "text-muted hover:text-foreground",
                )}
              >
                {label}
              </button>
            ))}
          </div>
          <label className="grid gap-1.5">
            <span className="text-sm font-semibold">Nome</span>
            <input
              className={inputClass}
              value={name}
              maxLength={120}
              placeholder={kind === "out" ? "Ex.: Aluguel, Presente da mãe, IPVA" : "Ex.: Salário, Freela, Reembolso"}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <div className="grid gap-4 sm:grid-cols-2">
            <MoneyInput label="Valor" value={amount} onChange={setAmount} />
            <label className="grid gap-1.5">
              <span className="text-sm font-semibold">{kind === "out" ? "Vence em" : "Entra em"}</span>
              <input type="date" className={inputClass} value={due} onChange={(e) => setDue(e.target.value)} />
            </label>
          </div>
          <label className="grid gap-1.5">
            <span className="text-sm font-semibold">Descrição</span>
            <textarea
              className={cx(inputClass, "min-h-20 py-2")}
              value={description}
              maxLength={1000}
              placeholder="Detalhes, forma de pagamento, para quem…"
              onChange={(e) => setDescription(e.target.value)}
            />
          </label>
          <label className="flex items-start gap-2.5 text-sm">
            <input
              type="checkbox"
              className="mt-0.5 size-4 accent-[var(--positive)]"
              checked={done}
              onChange={(e) => setDone(e.target.checked)}
            />
            <span>
              {kind === "out" ? "Já paguei" : "Já recebi"}
              {live && (
                <span className="block text-xs text-muted">
                  {kind === "out" ? "Já saiu do saldo: não desconta de novo." : "Já está no saldo: não soma de novo."}
                </span>
              )}
            </span>
          </label>
          {error && <ErrorNote>{error}</ErrorNote>}
          <div className="flex justify-end gap-2">
            <Button type="button" variant="ghost" onClick={() => close()}>
              Cancelar
            </Button>
            <Button type="submit" variant="primary">
              {item ? "Salvar" : `Lançar ${noun}`}
            </Button>
          </div>
        </form>
      )}
    </Dialog>
  );
}

function MoneyInput({
  label,
  hint,
  value,
  onChange,
  autoFocus,
}: {
  label: string;
  hint?: string;
  value: string;
  onChange: (v: string) => void;
  autoFocus?: boolean;
}) {
  return (
    <label className="grid gap-1.5">
      <span className="text-sm font-semibold">{label}</span>
      <span className="relative">
        <span className="pointer-events-none absolute top-1/2 left-3 -translate-y-1/2 text-sm text-muted">R$</span>
        <input
          inputMode="decimal"
          className={cx(inputClass, "w-full pl-9 tabular")}
          value={value}
          placeholder="0,00"
          autoFocus={autoFocus}
          onChange={(e) => onChange(e.target.value)}
        />
      </span>
      {hint && <span className="text-xs text-muted">{hint}</span>}
    </label>
  );
}
