import { useCallback, useEffect, useState } from "react";
import {
  ChevronDown,
  ChevronUp,
  FlaskConical,
  PhoneCall,
  RefreshCw,
  ShieldCheck,
  Volume2,
} from "lucide-react";

import { fetchVoiceScript, fetchVoiceSummary, getApiError, simulateVoiceCall } from "../lib/api";
import { formatDateTime, formatPaise, prettifyLabel } from "../lib/format";
import type { SimulatedCallResponse, VoiceScriptResponse, VoiceSummary } from "../types";
import { Badge } from "./Ui";

type Language = "en" | "hi" | "hinglish";
type Outcome = "answered" | "promise_captured" | "opted_out" | "voicemail" | "no_answer";

const LANGUAGES: Language[] = ["hinglish", "en", "hi"];
const OUTCOMES: Outcome[] = ["promise_captured", "answered", "voicemail", "no_answer", "opted_out"];

function speak(text: string, language: Language) {
  if (typeof window === "undefined" || !("speechSynthesis" in window)) {
    return false;
  }
  window.speechSynthesis.cancel();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = language === "hi" ? "hi-IN" : "en-IN";
  utterance.rate = 0.95;
  window.speechSynthesis.speak(utterance);
  return true;
}

export default function VoiceRecoveryPanel({
  onChanged,
  compact = false,
}: {
  onChanged?: () => void;
  compact?: boolean;
}) {
  const [summary, setSummary] = useState<VoiceSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [txnId, setTxnId] = useState<number | null>(null);
  const [language, setLanguage] = useState<Language>("hinglish");
  const [outcome, setOutcome] = useState<Outcome>("promise_captured");
  const [confirmHighValue, setConfirmHighValue] = useState(false);

  const [script, setScript] = useState<VoiceScriptResponse | null>(null);
  const [scriptBusy, setScriptBusy] = useState(false);
  const [simBusy, setSimBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [lastResult, setLastResult] = useState<SimulatedCallResponse | null>(null);
  const [expandedCall, setExpandedCall] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetchVoiceSummary();
      setSummary(res);
      setTxnId((current) => {
        if (current !== null && res.sample_targets.some((t) => t.transaction_id === current)) {
          return current;
        }
        return res.sample_targets[0]?.transaction_id ?? null;
      });
    } catch (err) {
      setError(getApiError(err, "Voice recovery data could not be loaded."));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  useEffect(() => {
    if (txnId === null) {
      setScript(null);
      return;
    }
    let active = true;
    setScriptBusy(true);
    fetchVoiceScript(txnId, language)
      .then((res) => {
        if (active) setScript(res);
      })
      .catch(() => {
        if (active) setScript(null);
      })
      .finally(() => {
        if (active) setScriptBusy(false);
      });
    return () => {
      active = false;
    };
  }, [txnId, language]);

  const handleSimulate = async () => {
    if (txnId === null) return;
    setSimBusy(true);
    setNotice(null);
    try {
      const res = await simulateVoiceCall({
        transaction_id: txnId,
        outcome,
        language,
        confirm_high_value: confirmHighValue,
      });
      setLastResult(res);
      if (res.status === "simulated") {
        setNotice(
          `Simulated call recorded: ${prettifyLabel(outcome)}` +
            (res.promise ? ` · Promise-to-Pay #${res.promise.id} created` : ""),
        );
      } else {
        setNotice(`Call blocked by policy: ${res.block_reason ?? "blocked"}`);
      }
      await load();
      onChanged?.();
    } catch (err) {
      setNotice(getApiError(err, "Simulated call could not be run."));
    } finally {
      setSimBusy(false);
    }
  };

  const handlePlay = (text: string, lang: Language) => {
    const ok = speak(text, lang);
    if (!ok) setNotice("SpeechSynthesis is not available in this browser.");
  };

  return (
    <section className="card p-5" aria-label="Voice recovery simulated panel">
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-white/[0.06] pb-3.5">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <PhoneCall className="h-4 w-4 text-[#10F5A0]" />
            <h3 className="section-title">Voice Recovery (Simulated)</h3>
            <Badge tone="warning">
              <FlaskConical className="h-3 w-3" /> Simulated
            </Badge>
          </div>
          <p className="section-subtitle">
            Compliant voice scripts in English, Hindi and Hinglish with TTS preview. No real call is placed.
          </p>
        </div>
        <button type="button" onClick={() => void load()} disabled={loading} className="btn-ghost h-8 px-3 text-[12px]">
          <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
          Refresh
        </button>
      </div>

      {error && (
        <div className="mt-3 rounded-[10px] border border-[#EF4444]/30 bg-[#EF4444]/10 p-3 text-[12px] text-[#F87171]">
          {error}
        </div>
      )}

      {summary && (
        <>
          <p className="mt-3 rounded-[8px] border border-[#F59E0B]/25 bg-[#F59E0B]/[0.05] px-3 py-2 text-[11.5px] text-[#F59E0B]">
            {summary.disclaimer} Call window {summary.call_window_ist} · max {summary.max_attempts_per_order} attempts per order.
          </p>

          <div className="mt-4 grid grid-cols-2 gap-2.5 sm:grid-cols-4">
            {summary.outcomes.slice(0, 4).map((key) => (
              <div key={key} className="card-subtle px-3 py-2.5">
                <div className="text-[11px] text-white/50">{prettifyLabel(key)}</div>
                <div className="tabular-num mt-0.5 text-[18px] font-semibold text-white">
                  {summary.outcome_counts[key] ?? 0}
                </div>
              </div>
            ))}
          </div>

          {!compact && (
            <div className="mt-4 grid grid-cols-1 gap-3 lg:grid-cols-2">
              <div className="card-subtle p-4">
                <div className="overline-tag">Simulate a call</div>
                <div className="mt-2 grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                  <label className="block sm:col-span-2">
                    <span className="field-label">Failed payment</span>
                    <select
                      value={txnId ?? ""}
                      onChange={(e) => setTxnId(e.target.value ? Number(e.target.value) : null)}
                      className="input"
                      aria-label="Voice call target transaction"
                    >
                      {summary.sample_targets.length === 0 && <option value="">No failed payments</option>}
                      {summary.sample_targets.map((t) => (
                        <option key={t.transaction_id} value={t.transaction_id}>
                          {t.order_id} · {t.customer_name} · {formatPaise(t.amount_paise)}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block">
                    <span className="field-label">Language</span>
                    <select
                      value={language}
                      onChange={(e) => setLanguage(e.target.value as Language)}
                      className="input"
                      aria-label="Voice script language"
                    >
                      {LANGUAGES.map((l) => (
                        <option key={l} value={l}>
                          {l === "en" ? "English" : l === "hi" ? "Hindi" : "Hinglish"}
                        </option>
                      ))}
                    </select>
                  </label>
                  <label className="block">
                    <span className="field-label">Outcome</span>
                    <select
                      value={outcome}
                      onChange={(e) => setOutcome(e.target.value as Outcome)}
                      className="input"
                      aria-label="Simulated call outcome"
                    >
                      {OUTCOMES.map((o) => (
                        <option key={o} value={o}>
                          {prettifyLabel(o)}
                        </option>
                      ))}
                    </select>
                  </label>
                </div>
                <label className="mt-2.5 flex items-start gap-2 text-[11.5px] text-white/65">
                  <input
                    type="checkbox"
                    checked={confirmHighValue}
                    onChange={(e) => setConfirmHighValue(e.target.checked)}
                    className="mt-0.5"
                  />
                  Operator approval for high-value orders (above auto-action limit)
                </label>
                <div className="mt-3 flex flex-wrap items-center gap-2">
                  <button
                    type="button"
                    onClick={() => void handleSimulate()}
                    disabled={simBusy || txnId === null}
                    className="btn-primary h-8 px-3.5 text-[12px]"
                  >
                    <PhoneCall className="h-3.5 w-3.5" />
                    {simBusy ? "Running simulated call…" : "Simulate call"}
                  </button>
                  {script && (
                    <button
                      type="button"
                      onClick={() => handlePlay(script.script, language)}
                      className="btn-secondary h-8 px-3 text-[12px]"
                    >
                      <Volume2 className="h-3.5 w-3.5" />
                      Play TTS preview
                    </button>
                  )}
                </div>
                {notice && <p className="mt-2 text-[11.5px] text-white/70">{notice}</p>}
              </div>

              <div className="card-subtle p-4">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <div className="overline-tag">Voice script preview</div>
                  {script && (
                    <Badge tone={script.guardrails.compliant ? "success" : "danger"}>
                      <ShieldCheck className="h-3 w-3" />
                      {script.guardrails.compliant ? "Guardrails passed" : "Guardrails failed"}
                    </Badge>
                  )}
                </div>
                {scriptBusy && <p className="mt-2 text-[12px] text-white/50">Loading script…</p>}
                {!scriptBusy && script && (
                  <>
                    <p className="mt-2 whitespace-pre-wrap text-[12.5px] leading-relaxed text-white/85">
                      {script.script}
                    </p>
                    <div className="mt-2 flex flex-wrap gap-1.5 text-[10.5px]">
                      <Badge tone={script.guardrails.required_disclosure_present ? "success" : "danger"}>
                        Identity + purpose
                      </Badge>
                      <Badge tone={script.guardrails.opt_out_present ? "success" : "danger"}>
                        Opt-out instruction
                      </Badge>
                      <Badge
                        tone={script.guardrails.prohibited_terms_found.length === 0 ? "success" : "danger"}
                      >
                        No pressure language
                      </Badge>
                      <Badge tone="warning">Simulated script</Badge>
                    </div>
                  </>
                )}
                {!scriptBusy && !script && (
                  <p className="mt-2 text-[12px] text-white/50">Select a failed payment to preview its script.</p>
                )}
                {lastResult && lastResult.status === "blocked" && (
                  <div className="mt-2 rounded-[8px] border border-[#EF4444]/25 bg-[#EF4444]/[0.06] px-3 py-2 text-[11.5px] text-[#F87171]">
                    Blocked: {lastResult.reasons.join("; ") || lastResult.block_reason}
                  </div>
                )}
              </div>
            </div>
          )}

          <div className="mt-4">
            <div className="overline-tag">Simulated call log &amp; transcripts</div>
            {summary.recent_calls.length === 0 ? (
              <p className="mt-2 text-[12px] text-white/50">
                No simulated calls yet. Run one above to see the transcript and outcome.
              </p>
            ) : (
              <div className="mt-2 overflow-x-auto">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Order</th>
                      <th>Outcome</th>
                      <th>Language</th>
                      <th className="text-right">Attempt</th>
                      <th>When</th>
                      <th className="text-right">Transcript</th>
                    </tr>
                  </thead>
                  <tbody>
                    {summary.recent_calls.map((c) => (
                      <FragmentRow
                        key={c.id}
                        call={c}
                        expanded={expandedCall === c.id}
                        onToggle={() => setExpandedCall(expandedCall === c.id ? null : c.id)}
                        onPlay={() => handlePlay(c.script_text, c.language as Language)}
                      />
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </>
      )}
    </section>
  );
}

function FragmentRow({
  call,
  expanded,
  onToggle,
  onPlay,
}: {
  call: VoiceSummary["recent_calls"][number];
  expanded: boolean;
  onToggle: () => void;
  onPlay: () => void;
}) {
  return (
    <>
      <tr>
        <td className="font-mono text-[12px] text-[#10F5A0]">{call.order_id}</td>
        <td>
          <Badge
            tone={
              call.outcome === "promise_captured"
                ? "success"
                : call.outcome === "opted_out"
                  ? "danger"
                  : call.outcome === "answered"
                    ? "info"
                    : "neutral"
            }
          >
            {prettifyLabel(call.outcome)}
          </Badge>
        </td>
        <td className="text-[12px] uppercase text-white/65">{call.language}</td>
        <td className="tabular-num text-right text-[12px]">{call.attempt_number}</td>
        <td className="tabular-num text-[12px] text-white/60">
          {call.created_at ? formatDateTime(call.created_at) : "—"}
        </td>
        <td className="text-right">
          <div className="inline-flex items-center gap-1.5">
            <button type="button" onClick={onPlay} className="btn-icon h-7 w-7" aria-label="Play transcript TTS">
              <Volume2 className="h-3.5 w-3.5" />
            </button>
            <button
              type="button"
              onClick={onToggle}
              className="btn-ghost h-7 px-2 text-[11px]"
              aria-expanded={expanded}
            >
              {expanded ? <ChevronUp className="h-3.5 w-3.5" /> : <ChevronDown className="h-3.5 w-3.5" />}
              {expanded ? "Hide" : "View"}
            </button>
          </div>
        </td>
      </tr>
      {expanded && (
        <tr>
          <td colSpan={6} className="bg-white/[0.02]">
            <div className="flex flex-wrap items-center gap-2 pb-1 text-[10.5px]">
              <Badge tone="warning">Simulated transcript</Badge>
              <span className="font-mono text-white/45">{call.provider}</span>
              {call.promise_id && <Badge tone="success">Promise-to-Pay #{call.promise_id}</Badge>}
            </div>
            <p className="whitespace-pre-wrap text-[12.5px] leading-relaxed text-white/80">{call.script_text}</p>
          </td>
        </tr>
      )}
    </>
  );
}
