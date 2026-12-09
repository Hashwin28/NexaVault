import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertCircle,
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  Clock,
  RefreshCw,
} from 'lucide-react';
import { adminApi } from '../../api/adminApi';

export const DepartmentHealthSection = ({ onNavigate }) => {
  const [health, setHealth] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const loadHealth = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await adminApi.getDepartmentHealth();
      setHealth(data);
    } catch (err) {
      setError(err?.message || 'Failed to load department health analytics.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadHealth();
  }, [loadHealth]);

  const ageing = health?.review_queue_ageing;
  const subStats = health?.submission_statistics;
  const atRisk = health?.teams_at_risk;
  const wsProgress = health?.workspace_evaluation_progress || [];
  const needsAttention = health?.needs_attention || [];

  const maxBucketCount = Math.max(
    1,
    ...((ageing?.buckets || []).map((b) => b.count || 0))
  );

  return (
    <section
      aria-label="Department Health Analytics"
      data-testid="department-health-section"
      className="bg-[#11181C] border border-[#1B262E] rounded-lg p-5 space-y-5 font-sans"
    >
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[#1B262E] pb-3.5">
        <div className="flex items-center gap-2.5">
          <Activity size={16} className="text-amber-400 shrink-0" />
          <div>
            <h3 className="text-sm font-bold text-slate-100">
              Department Health Analytics
            </h3>
            <p className="text-[11px] text-slate-400">
              Read-only operational telemetry · queue ageing, at-risk teams, and evaluation progress
            </p>
          </div>
        </div>
        <button
          type="button"
          onClick={loadHealth}
          disabled={loading}
          className="px-3 py-1 rounded bg-[#0B0F12] hover:bg-[#161F26] border border-[#1B262E] text-xs text-slate-300 inline-flex items-center gap-1.5 self-start sm:self-auto disabled:opacity-50"
        >
          <RefreshCw size={12} className={loading ? 'animate-spin' : ''} />
          <span>Refresh</span>
        </button>
      </div>

      {loading ? (
        <div className="py-8 flex items-center justify-center gap-2 text-xs text-slate-400 font-mono">
          <div className="w-4 h-4 rounded-full border-2 border-amber-500/20 border-t-amber-400 animate-spin" />
          <span>Loading department health metrics...</span>
        </div>
      ) : error ? (
        <div
          role="alert"
          className="p-3.5 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center justify-between gap-2"
        >
          <span className="inline-flex items-center gap-1.5">
            <AlertCircle size={14} className="shrink-0" />
            <span>{error}</span>
          </span>
          <button
            type="button"
            onClick={loadHealth}
            className="px-2.5 py-1 rounded bg-rose-500/20 hover:bg-rose-500/30 text-rose-200 font-medium inline-flex items-center gap-1"
          >
            <RefreshCw size={11} />
            <span>Retry</span>
          </button>
        </div>
      ) : !health ? null : (
        <div className="space-y-5">
          {/* Needs Attention Summary */}
          <div className="space-y-2">
            <h4 className="text-[11px] font-mono uppercase tracking-wider text-slate-400 font-semibold">
              Needs Attention
            </h4>
            {needsAttention.length === 0 ? (
              <div className="p-3 rounded-lg bg-emerald-500/5 border border-emerald-500/20 text-xs text-emerald-300 inline-flex items-center gap-2 w-full">
                <CheckCircle2 size={14} className="shrink-0" />
                <span>No urgent departmental bottlenecks detected.</span>
              </div>
            ) : (
              <div className="grid grid-cols-1 md:grid-cols-3 gap-3">
                {needsAttention.map((item, idx) => (
                  <button
                    key={idx}
                    type="button"
                    onClick={() => onNavigate && onNavigate(item.target_view)}
                    className={`p-3 rounded-lg border text-left transition-colors flex flex-col justify-between gap-2 ${
                      item.severity === 'high'
                        ? 'bg-rose-950/20 hover:bg-rose-950/35 border-rose-500/30'
                        : 'bg-amber-950/20 hover:bg-amber-950/35 border-amber-500/30'
                    }`}
                  >
                    <div className="space-y-1">
                      <div className="flex items-center gap-1.5 text-xs font-semibold text-slate-100">
                        <AlertTriangle
                          size={13}
                          className={item.severity === 'high' ? 'text-rose-400' : 'text-amber-400'}
                        />
                        <span>{item.title}</span>
                      </div>
                      <p className="text-[11px] text-slate-400 leading-snug">{item.detail}</p>
                    </div>
                    <span className="text-[11px] font-mono text-amber-300 inline-flex items-center gap-1">
                      <span>Inspect in {item.target_view}</span>
                      <ArrowRight size={11} />
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>

          {/* Queue Ageing & Submission/Publication Stats */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Review Queue Ageing */}
            <div className="p-4 rounded-lg bg-[#0B0F12] border border-[#1B262E] space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold text-slate-200 inline-flex items-center gap-1.5">
                  <Clock size={13} className="text-amber-400" />
                  <span>Review Queue Ageing</span>
                </h4>
                <span className="text-[11px] font-mono text-rose-300">
                  {ageing?.delayed_evaluations_count || 0} delayed (≥ {health.thresholds?.delayed_evaluation_days ?? 3}d)
                </span>
              </div>

              <div className="space-y-2">
                {(ageing?.buckets || []).map((bucket) => {
                  const widthPct = Math.round(((bucket.count || 0) / maxBucketCount) * 100);
                  return (
                    <div key={bucket.label} className="space-y-1 text-[11px] font-mono">
                      <div className="flex justify-between text-slate-300">
                        <span>{bucket.label}</span>
                        <span>{bucket.count}</span>
                      </div>
                      <div className="w-full h-1.5 rounded-full bg-[#11181C] overflow-hidden">
                        <div
                          className={`h-full rounded-full ${
                            bucket.label.startsWith('8+')
                              ? 'bg-rose-400'
                              : bucket.label.startsWith('3-')
                              ? 'bg-amber-400'
                              : 'bg-teal-400'
                          }`}
                          style={{ width: `${bucket.count > 0 ? Math.max(6, widthPct) : 0}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Submission, Evaluation & Publication Statistics */}
            <div className="p-4 rounded-lg bg-[#0B0F12] border border-[#1B262E] space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold text-slate-200">
                  Submission & Publication Funnel
                </h4>
                <span className="text-[11px] font-mono text-teal-300">
                  {subStats?.publication_rate_pct ?? 0}% published
                </span>
              </div>
              <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-xs">
                {[
                  ['Total', subStats?.total_submissions ?? 0, 'text-slate-100'],
                  ['Pending', subStats?.pending_review ?? 0, 'text-amber-300'],
                  ['In Review', subStats?.in_review ?? 0, 'text-sky-300'],
                  ['Evaluated', subStats?.evaluated ?? 0, 'text-teal-300'],
                  ['Published', subStats?.published ?? 0, 'text-emerald-300'],
                ].map(([label, val, color]) => (
                  <div key={label} className="p-2.5 rounded bg-[#11181C] border border-[#1B262E]">
                    <div className="text-[10px] font-mono uppercase text-slate-400">{label}</div>
                    <div className={`text-lg font-bold font-mono ${color}`}>{val}</div>
                  </div>
                ))}
              </div>
            </div>
          </div>

          {/* Teams at Risk & Workspace Evaluation Progress */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Teams at Risk */}
            <div className="p-4 rounded-lg bg-[#0B0F12] border border-[#1B262E] space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold text-slate-200">
                  Teams at Risk ({atRisk?.total_at_risk || 0})
                </h4>
                <button
                  type="button"
                  onClick={() => onNavigate && onNavigate('projects')}
                  className="text-[11px] text-amber-400 hover:text-amber-300 font-mono"
                >
                  View Projects →
                </button>
              </div>
              {!atRisk?.items?.length ? (
                <p className="text-xs text-slate-500 py-3">
                  No teams flagged for missed deadlines or inactivity.
                </p>
              ) : (
                <ul className="space-y-2">
                  {atRisk.items.map((team) => (
                    <li
                      key={team.project_id}
                      className="p-2.5 rounded bg-[#11181C] border border-[#1B262E] text-xs space-y-1"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="font-semibold text-slate-100 truncate">
                          {team.project_name}
                        </span>
                        <span className="text-[10px] font-mono text-slate-400 shrink-0">
                          {team.workspace_id}
                        </span>
                      </div>
                      <div className="text-[11px] text-rose-300">
                        {team.reasons.join(' · ')}
                      </div>
                    </li>
                  ))}
                </ul>
              )}
            </div>

            {/* Workspace Evaluation Completion Progress */}
            <div className="p-4 rounded-lg bg-[#0B0F12] border border-[#1B262E] space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-semibold text-slate-200">
                  Workspace Evaluation Completion
                </h4>
                <button
                  type="button"
                  onClick={() => onNavigate && onNavigate('workspaces')}
                  className="text-[11px] text-amber-400 hover:text-amber-300 font-mono"
                >
                  Manage →
                </button>
              </div>
              {wsProgress.length === 0 ? (
                <p className="text-xs text-slate-500 py-3">
                  No workspaces configured in this department yet.
                </p>
              ) : (
                <div className="space-y-2.5">
                  {wsProgress.slice(0, 5).map((ws) => (
                    <div key={ws.workspace_id} className="space-y-1 text-xs">
                      <div className="flex items-center justify-between gap-2">
                        <span className="text-slate-200 font-medium truncate">
                          {ws.workspace_name}
                        </span>
                        <span className="text-[11px] font-mono text-slate-400 shrink-0">
                          {ws.evaluated_count}/{ws.expected_submissions} ({ws.completion_percentage}%)
                        </span>
                      </div>
                      <div className="w-full h-1.5 rounded-full bg-[#11181C] overflow-hidden">
                        <div
                          className="h-full rounded-full bg-teal-400"
                          style={{ width: `${Math.min(100, ws.completion_percentage || 0)}%` }}
                        />
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </section>
  );
};
