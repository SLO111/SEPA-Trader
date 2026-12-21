"use client";

import { useEffect, useState } from "react";
import { api, clearApiCache, post, put } from "@/lib/api";

type Rules = { manage: boolean; market_filter: boolean; earnings_days: number; min_stop_atr: number; ai_min_prob: number; news: boolean; max_ideas: number };
type RulesResp = { rules: Rules; defaults: Rules; gate: { active?: boolean; dropped?: number; min_prob?: number; sides?: string[] };
  cut?: { active?: boolean; kept?: number; removed?: number; entered?: number; max?: number }; news_reader: string };
type Variant = {
  label: string; ideas: number; entered: number; closed: number; win_rate: number | null; avg_r: number | null; total_r: number | null;
  breakeven: number; kept_pct: number; by_setup: Record<string, { closed: number; win_rate: number; avg_r: number }>;
};
type Lab = {
  running: boolean; interrupted: boolean; stage?: string; started_at?: string; finished_at?: string | null; error?: string | null;
  result?: {
    variants: Record<string, Variant>; dates: number; per_day?: number | null; start: string | null; end: string | null; stocks: number; every: number; years_of_data?: number;
    ai: { model: boolean; trusted: string[]; rated: number; dropped: number; min_prob: number };
  } | null;
};

const SWITCHES: { key: keyof Rules; label: string; help: string }[] = [
  { key: "manage", label: "Trade management", help: "At the trim, half is sold and the stop moves to the entry (a trade that reached its trim can't become a full loss)." },
  { key: "market_filter", label: "Market filter", help: "Longs only when the region's index trends up (daily and weekly); shorts only when its weekly trend is down." },
  { key: "news", label: "News (vnicornAI tone)", help: "No long after strongly negative news (no short after strongly positive), a boost for news that agrees, and NEWS ideas when price and volume confirm." },
];

const r1 = (v: number | null | undefined, unit = "") => (v === null || v === undefined ? "—" : `${v > 0 && unit === "R" ? "+" : ""}${v}${unit}`);

/** Admin: the trade-idea quality rules (switches) and the lab that replays them on two years of real prices. */
export default function IdeasLab() {
  const [rules, setRules] = useState<RulesResp | null>(null);
  const [lab, setLab] = useState<Lab | null>(null);
  const [err, setErr] = useState("");
  const pollLab = () => {
    clearApiCache();
    return api<Lab>("/api/admin/ideas-lab").then(setLab).catch(() => {});
  };
  useEffect(() => {
    api<RulesResp>("/api/admin/ideas-rules").then(setRules).catch(() => {});
    pollLab();
  }, []);
  useEffect(() => {
    if (!lab?.running) return;
    const t = setInterval(pollLab, 5000);
    return () => clearInterval(t);
  }, [lab?.running]);

  const save = async (patch: Partial<Rules>) => {
    setErr("");
    try {
      setRules(await put<RulesResp>("/api/admin/ideas-rules", patch));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };
  const run = async () => {
    setErr("");
    try {
      setLab(await post<Lab>("/api/admin/ideas-lab", {}));
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    }
  };
  const r = rules?.rules;
  const res = lab?.result;
  const base = res?.variants.baseline;
  return (
    <div className="mb-8 rounded-xl border border-line bg-panel p-4" data-testid="ideas-lab">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div>
          <h2 className="font-semibold">Trade idea rules &amp; Ideas lab</h2>
          <p className="text-xs text-muted">
            Rules that aim for a higher win rate. The lab replays them on the last two years of real prices (most liquid 500 US stocks), so you
            can see what each one does before keeping it on. New ideas use the switches from the next batch.
          </p>
        </div>
        <button onClick={run} disabled={!!lab?.running} className="rounded-md bg-accent px-3 py-1.5 text-sm font-medium text-white hover:opacity-90 disabled:opacity-50">
          {lab?.running ? "Running…" : "Run the lab"}
        </button>
      </div>

      {r && (
        <div className="mt-3 grid gap-2 md:grid-cols-2">
          {SWITCHES.map((s) => (
            <label key={s.key} className="flex cursor-pointer items-start gap-2 rounded-lg bg-panel-2/50 p-2 text-sm" title={s.help}>
              <input type="checkbox" className="mt-1" checked={!!r[s.key]} onChange={(e) => save({ [s.key]: e.target.checked })} />
              <span>
                {s.label}
                <span className="block text-[11px] text-muted">{s.help}</span>
              </span>
            </label>
          ))}
          <label className="flex items-center justify-between gap-2 rounded-lg bg-panel-2/50 p-2 text-sm md:col-span-2">
            <span>Ideas in Signals<span className="block text-[11px] text-muted">only the best ones stay open: running trades count too, waiting ideas compete for the rest (0 = no limit)</span></span>
            <input type="number" min={0} max={2000} step={10} value={r.max_ideas} onChange={(e) => save({ max_ideas: Number(e.target.value) })}
              className="w-20 rounded border border-line bg-panel px-2 py-1 text-right" />
          </label>
          <label className="flex items-center justify-between gap-2 rounded-lg bg-panel-2/50 p-2 text-sm">
            <span>Skip stocks reporting within<span className="block text-[11px] text-muted">days (0 = off)</span></span>
            <input type="number" min={0} max={30} value={r.earnings_days} onChange={(e) => save({ earnings_days: Number(e.target.value) })}
              className="w-16 rounded border border-line bg-panel px-2 py-1 text-right" />
          </label>
          <label className="flex items-center justify-between gap-2 rounded-lg bg-panel-2/50 p-2 text-sm">
            <span>Minimum stop distance<span className="block text-[11px] text-muted">in ATRs, so normal noise doesn&apos;t stop the trade (0 = off)</span></span>
            <input type="number" min={0} max={4} step={0.25} value={r.min_stop_atr} onChange={(e) => save({ min_stop_atr: Number(e.target.value) })}
              className="w-16 rounded border border-line bg-panel px-2 py-1 text-right" />
          </label>
          <label className="flex items-center justify-between gap-2 rounded-lg bg-panel-2/50 p-2 text-sm">
            <span>vnicornAI minimum chance<span className="block text-[11px] text-muted">drops rules ideas below it, only while the model is trusted (0 = off)</span></span>
            <span className="flex items-center gap-1">
              <input type="number" min={0} max={80} step={5} value={Math.round(r.ai_min_prob * 100)} onChange={(e) => save({ ai_min_prob: Number(e.target.value) / 100 })}
                className="w-16 rounded border border-line bg-panel px-2 py-1 text-right" />%
            </span>
          </label>
        </div>
      )}
      {rules && (
        <p className="mt-2 text-[11px] text-muted">
          News reader: {rules.news_reader === "finbert" ? "vnicornAI language model (FinBERT)" : "financial word list (small server)"}.{" "}
          {rules.gate?.active
            ? `vnicornAI minimum active on ${rules.gate.sides?.join(" and ")}: dropped ${rules.gate.dropped ?? 0} ideas in the last batch.`
            : "vnicornAI minimum not filtering (off, or the model isn't trusted yet)."}
          {rules.cut?.active && rules.cut.kept !== undefined &&
            ` Last batch: kept the best ${rules.cut.kept} waiting ideas (+${rules.cut.entered ?? 0} running trades), removed ${rules.cut.removed ?? 0}.`}
        </p>
      )}

      {lab?.running && (
        <p className="mt-3 flex items-center gap-2 text-xs text-text">
          <span className="h-2 w-2 animate-pulse rounded-full bg-accent" /> {lab.stage ?? "Starting"}…
        </p>
      )}
      {!lab?.running && lab?.interrupted && <p className="mt-3 text-xs text-amber-300">The server restarted during the last lab run (at “{lab.stage}”). Run it again.</p>}
      {!lab?.running && lab?.error && <p className="mt-3 text-xs text-down">Failed at “{lab.stage}”: {lab.error}</p>}

      {res && base && (
        <div className="mt-3 overflow-x-auto">
          <p className="mb-2 text-xs text-muted">
            Replayed {res.start} → {res.end}: {res.dates} dates (every {res.every} sessions), {res.stocks} stocks, {res.years_of_data ?? 3} years of data.
            {lab?.finished_at && ` Run ${new Date(lab.finished_at).toLocaleString("en-US")}.`}
          </p>
          <table className="w-full min-w-[640px] text-sm">
            <thead className="text-left text-[11px] uppercase tracking-wide text-muted">
              <tr>
                <th className="px-2 py-1.5">Variant</th><th className="px-2 py-1.5 text-right">Ideas</th><th className="px-2 py-1.5 text-right">Kept</th>
                <th className="px-2 py-1.5 text-right">Closed</th><th className="px-2 py-1.5 text-right">Win rate</th><th className="px-2 py-1.5 text-right">Avg</th>
                <th className="px-2 py-1.5 text-right">Total</th><th className="px-2 py-1.5 text-right">B/E</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(res.variants).map(([k, v]) => {
                const better = v.win_rate !== null && base.win_rate !== null && v.win_rate > base.win_rate;
                return (
                  <tr key={k} className="border-t border-line">
                    <td className="px-2 py-1.5">{v.label}</td>
                    <td className="tabular px-2 py-1.5 text-right">{v.ideas}</td>
                    <td className="tabular px-2 py-1.5 text-right text-muted">{v.kept_pct}%</td>
                    <td className="tabular px-2 py-1.5 text-right">{v.closed}</td>
                    <td className={`tabular px-2 py-1.5 text-right font-semibold ${better ? "text-up" : ""}`}>{r1(v.win_rate, "%")}</td>
                    <td className={`tabular px-2 py-1.5 text-right ${(v.avg_r ?? 0) > 0 ? "text-up" : (v.avg_r ?? 0) < 0 ? "text-down" : ""}`}>{r1(v.avg_r, "R")}</td>
                    <td className="tabular px-2 py-1.5 text-right">{r1(v.total_r, "R")}</td>
                    <td className="tabular px-2 py-1.5 text-right text-muted">{v.breakeven}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-2 text-[11px] text-muted">
            {res.ai.model
              ? `vnicornAI (a lab model trained only on prices before ${res.start}) ${res.ai.trusted.length ? `was trusted on ${res.ai.trusted.join(" and ")}, rated ${res.ai.rated} ideas and dropped ${res.ai.dropped}` : "wasn't trusted, so it filtered nothing"}.`
              : "No vnicornAI model in this run (minimum off or not enough history), so the last row equals Management + filters."}{" "}
            {res.per_day ? `“Best ideas only” keeps the top ${res.per_day} a day (about ${r?.max_ideas ?? res.per_day * 10} open at a time). ` : ""}
            Win rate alone isn&apos;t the goal: keep a rule when the average R stays positive too. News can&apos;t be replayed (no free headline history);
            its record builds up live under the NEWS setup in Signals. Earnings dates aren&apos;t replayed either.
          </p>
        </div>
      )}
      {err && <p className="mt-2 text-xs text-down">{err}</p>}
    </div>
  );
}
