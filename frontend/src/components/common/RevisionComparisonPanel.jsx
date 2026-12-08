import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  ArrowRight,
  ChevronDown,
  ChevronUp,
  GitCompare,
  RefreshCw,
} from 'lucide-react';
import { submissionApi } from '../../api/submissionApi';

export const RevisionComparisonPanel = ({ submissionId }) => {
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [showUnchanged, setShowUnchanged] = useState(false);
  const [baseVer, setBaseVer] = useState(null);
  const [targetVer, setTargetVer] = useState(null);

  const loadComparison = useCallback(
    async (baseNum = null, targetNum = null) => {
      if (!submissionId) return;
      setLoading(true);
      setError(null);
      try {
        const res = await submissionApi.compareSubmission(submissionId, {
          baseVersionNumber: baseNum,
          targetVersionNumber: targetNum,
        });
        setData(res);
        if (res?.base_version?.version_number) {
          setBaseVer(res.base_version.version_number);
        }
        if (res?.target_version?.version_number) {
          setTargetVer(res.target_version.version_number);
        }
      } catch (err) {
        setError(err?.message || 'Unable to load revision comparison.');
      } finally {
        setLoading(false);
      }
    },
    [submissionId]
  );

  useEffect(() => {
    loadComparison(null, null);
  }, [loadComparison]);

  if (loading) {
    return (
      <div className="p-4 rounded-lg bg-[#0B0F12] border border-[#1B262E] flex items-center gap-2 text-xs text-slate-400 font-mono">
        <div className="w-3.5 h-3.5 rounded-full border-2 border-teal-500/20 border-t-teal-400 animate-spin" />
        <span>Loading revision comparison...</span>
      </div>
    );
  }

  if (error) {
    return (
      <div
        role="alert"
        className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center justify-between gap-2"
      >
        <span className="inline-flex items-center gap-1.5">
          <AlertCircle size={14} className="shrink-0" />
          <span>{error}</span>
        </span>
        <button
          type="button"
          onClick={() => loadComparison(baseVer, targetVer)}
          className="px-2.5 py-1 rounded bg-rose-500/20 hover:bg-rose-500/30 text-rose-200 font-medium inline-flex items-center gap-1"
        >
          <RefreshCw size={11} />
          <span>Retry</span>
        </button>
      </div>
    );
  }

  if (!data) return null;

  const statusTrail = Array.isArray(data.status_trail) ? data.status_trail : [];
  const diffs = Array.isArray(data.diffs) ? data.diffs : [];
  const changedDiffs = diffs.filter((d) => d.changed);
  const unchangedDiffs = diffs.filter((d) => !d.changed);
  const visibleDiffs = showUnchanged ? diffs : changedDiffs;

  return (
    <section
      aria-label="Revision Comparison"
      data-testid="revision-comparison-panel"
      className="p-4 rounded-xl bg-[#0B0F12] border border-[#1B262E] space-y-4 text-xs"
    >
      {/* Status Trail */}
      {statusTrail.length > 0 && (
        <div className="space-y-1.5">
          <span className="text-[10px] font-mono uppercase tracking-wider text-slate-400 font-semibold block">
            Revision Status Trail
          </span>
          <div className="flex items-center gap-1.5 flex-wrap" data-testid="revision-status-trail">
            {statusTrail.map((step, idx) => (
              <React.Fragment key={`${step}-${idx}`}>
                <span className="px-2 py-0.5 rounded bg-[#11181C] border border-[#1B262E] text-[11px] font-mono text-slate-200">
                  {step}
                </span>
                {idx < statusTrail.length - 1 && (
                  <ArrowRight size={11} className="text-slate-500 shrink-0" />
                )}
              </React.Fragment>
            ))}
          </div>
        </div>
      )}

      {!data.has_previous ? (
        <div className="p-3 rounded-lg bg-[#11181C] border border-[#1B262E] text-slate-400">
          First submission — no previous version to compare.
        </div>
      ) : (
        <div className="space-y-3">
          {/* Header & Version Selectors */}
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 border-t border-[#1B262E] pt-3">
            <div className="flex items-center gap-2 font-semibold text-slate-200">
              <GitCompare size={14} className="text-teal-400" />
              <span>
                Comparing v{data.base_version?.version_number} vs v{data.target_version?.version_number}
              </span>
            </div>

            {Array.isArray(data.available_versions) && data.available_versions.length > 2 && (
              <div className="flex items-center gap-2 text-[11px] font-mono">
                <label className="text-slate-400">
                  Base:
                  <select
                    aria-label="Base version"
                    value={baseVer || ''}
                    onChange={(e) => {
                      const nextBase = Number(e.target.value);
                      setBaseVer(nextBase);
                      if (nextBase && targetVer && nextBase !== targetVer) {
                        loadComparison(nextBase, targetVer);
                      }
                    }}
                    className="ml-1 px-1.5 py-0.5 rounded bg-[#11181C] border border-[#1B262E] text-slate-200"
                  >
                    {data.available_versions.map((vn) => (
                      <option key={`base-${vn}`} value={vn} disabled={vn === targetVer}>
                        v{vn}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="text-slate-400">
                  Target:
                  <select
                    aria-label="Target version"
                    value={targetVer || ''}
                    onChange={(e) => {
                      const nextTarget = Number(e.target.value);
                      setTargetVer(nextTarget);
                      if (baseVer && nextTarget && baseVer !== nextTarget) {
                        loadComparison(baseVer, nextTarget);
                      }
                    }}
                    className="ml-1 px-1.5 py-0.5 rounded bg-[#11181C] border border-[#1B262E] text-slate-200"
                  >
                    {data.available_versions.map((vn) => (
                      <option key={`target-${vn}`} value={vn} disabled={vn === baseVer}>
                        v{vn}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
            )}
          </div>

          {changedDiffs.length === 0 && !showUnchanged && (
            <div className="p-3 rounded bg-[#11181C] border border-[#1B262E] text-slate-400">
              No field differences detected between v{data.base_version?.version_number} and v{data.target_version?.version_number}.
            </div>
          )}

          {/* Field Diffs */}
          <div className="space-y-2.5">
            {visibleDiffs.map((diff) => (
              <div
                key={diff.field}
                data-testid={`diff-row-${diff.field}`}
                className={`p-3 rounded-lg border space-y-2 ${
                  diff.changed
                    ? 'bg-teal-950/15 border-teal-500/30'
                    : 'bg-[#11181C] border-[#1B262E]'
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-mono font-semibold text-slate-200">{diff.label}</span>
                  <span
                    className={`text-[10px] font-mono px-1.5 py-0.5 rounded border uppercase ${
                      diff.changed
                        ? 'bg-teal-500/15 text-teal-300 border-teal-500/30'
                        : 'bg-slate-800 text-slate-400 border-slate-700'
                    }`}
                  >
                    {diff.changed ? 'Changed' : 'Unchanged'}
                  </span>
                </div>

                {diff.missing ? (
                  <p className="text-slate-500 italic">Not provided in either version.</p>
                ) : (
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2.5">
                    <div className="p-2 rounded bg-[#080C0E] border border-[#1B262E] space-y-1">
                      <span className="text-[10px] font-mono text-slate-500 uppercase block">
                        Previous (v{data.base_version?.version_number})
                      </span>
                      <p className="text-slate-400 whitespace-pre-wrap break-words">
                        {diff.previous || 'Not provided'}
                      </p>
                    </div>
                    <div className="p-2 rounded bg-[#080C0E] border border-teal-500/20 space-y-1">
                      <span className="text-[10px] font-mono text-teal-400 uppercase block">
                        Latest (v{data.target_version?.version_number})
                      </span>
                      <p className="text-slate-100 whitespace-pre-wrap break-words">
                        {diff.current || 'Not provided'}
                      </p>
                    </div>
                  </div>
                )}
              </div>
            ))}
          </div>

          {unchangedDiffs.length > 0 && (
            <button
              type="button"
              onClick={() => setShowUnchanged((prev) => !prev)}
              className="text-[11px] font-mono text-slate-400 hover:text-teal-300 inline-flex items-center gap-1"
            >
              {showUnchanged ? <ChevronUp size={13} /> : <ChevronDown size={13} />}
              <span>
                {showUnchanged
                  ? `Hide unchanged fields (${unchangedDiffs.length})`
                  : `Show unchanged fields (${unchangedDiffs.length})`}
              </span>
            </button>
          )}
        </div>
      )}
    </section>
  );
};
