import React, { useState, useEffect } from 'react';
import {
  Award,
  Calendar,
  AlertCircle,
  RefreshCw,
  FolderGit2,
  Clock,
  Lock,
  History,
} from 'lucide-react';
import { resultApi } from '../../api/resultApi';

export const ResultsView = () => {
  const [summaryData, setSummaryData] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState('ALL');
  const [activeTab, setActiveTab] = useState('overview'); // 'overview' | 'group-results'
  const [academicYear, setAcademicYear] = useState('ALL');

  // Group-wise results state
  const [groupResultsData, setGroupResultsData] = useState(null);
  const [loadingGroups, setLoadingGroups] = useState(false);

  // Individual evaluation detail modal state
  const [detailData, setDetailData] = useState(null);
  const [loadingDetail, setLoadingDetail] = useState(false);
  const [detailError, setDetailError] = useState(null);

  const fetchResults = async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await resultApi.getMyResults();
      setSummaryData(data);
    } catch (err) {
      setError(err.message || 'Failed to fetch academic results.');
    } finally {
      setLoading(false);
    }
  };

  const fetchGroupResults = async (yr = academicYear) => {
    if (typeof resultApi.getMyGroupResults !== 'function') return;
    setLoadingGroups(true);
    try {
      const data = await resultApi.getMyGroupResults(yr);
      setGroupResultsData(data);
    } catch (err) {
      console.error('Failed to load group-wise results:', err);
    } finally {
      setLoadingGroups(false);
    }
  };

  const handleOpenDetail = async (entryId) => {
    if (!entryId || typeof resultApi.getMyResultDetail !== 'function') return;
    setLoadingDetail(true);
    setDetailError(null);
    setDetailData({ loading: true });
    try {
      const data = await resultApi.getMyResultDetail(entryId);
      setDetailData(data);
    } catch (err) {
      setDetailError(err.message || 'Unable to load evaluation details.');
      setDetailData(null);
    } finally {
      setLoadingDetail(false);
    }
  };

  useEffect(() => {
    fetchResults();
    fetchGroupResults('ALL');
  }, []);

  useEffect(() => {
    if (activeTab === 'group-results') {
      fetchGroupResults(academicYear);
    }
  }, [academicYear, activeTab]);

  const workspaces = summaryData?.workspaces || [];
  const flatResults = summaryData?.results || [];
  const overviewYears = Array.from(
    new Set([
      ...workspaces.map((w) => w.workspace_term).filter(Boolean),
      ...(groupResultsData?.academic_years || []),
    ])
  );
  const visibleWorkspaces = workspaces.filter((w) => {
    if (selectedWorkspaceId !== 'ALL' && w.workspace_id !== selectedWorkspaceId) return false;
    if (academicYear !== 'ALL' && w.workspace_term !== academicYear) return false;
    return true;
  });

  return (
    <div className="space-y-8 select-none">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4">
        <div>
          <h1 className="text-2xl sm:text-3xl font-extrabold text-white font-sans tracking-tight">
            Academic Results & Marks
          </h1>
          <p className="text-sm text-slate-400 mt-1 font-sans">
            Official published evaluation marks, round weights, criteria, and feedback organized by course workspace.
          </p>
        </div>
        <button
          type="button"
          onClick={() => {
            fetchResults();
            fetchGroupResults(academicYear);
          }}
          disabled={loading}
          className="flex items-center gap-2 px-4 py-2 bg-vault-surface border border-vault-border/60 hover:border-teal-500/40 text-slate-200 text-xs rounded-xl font-sans transition-all disabled:opacity-50 self-start sm:self-auto"
        >
          <RefreshCw size={14} className={loading ? 'animate-spin' : ''} />
          <span>Refresh Results</span>
        </button>
      </div>

      {/* View Mode Tabs & Academic Year Selector */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-hairline pb-3">
        <div className="flex items-center gap-2">
          <button
            type="button"
            onClick={() => setActiveTab('overview')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
              activeTab === 'overview'
                ? 'bg-accent-subtle text-accent border-accent-border font-semibold'
                : 'bg-surface text-ink-secondary border-hairline hover:text-ink'
            }`}
          >
            Results Overview
          </button>
          <button
            type="button"
            onClick={() => setActiveTab('group-results')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-medium border transition-colors ${
              activeTab === 'group-results'
                ? 'bg-accent-subtle text-accent border-accent-border font-semibold'
                : 'bg-surface text-ink-secondary border-hairline hover:text-ink'
            }`}
          >
            Group-wise Results
          </button>
        </div>

        {overviewYears.length > 0 && (
          <div className="flex items-center gap-2">
            <label className="text-[11px] font-mono uppercase text-ink-muted">Academic Year:</label>
            <select
              value={academicYear}
              onChange={(e) => setAcademicYear(e.target.value)}
              className="bg-surface border border-hairline rounded-lg px-3 py-1.5 text-xs text-ink outline-none focus:border-accent"
            >
              <option value="ALL">All Years</option>
              {overviewYears.map((yr) => (
                <option key={yr} value={yr}>{yr}</option>
              ))}
            </select>
          </div>
        )}
      </div>

      {error && (
        <div
          role="alert"
          className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/20 text-rose-300 text-xs flex items-center justify-between gap-2"
        >
          <span className="inline-flex items-center gap-2">
            <AlertCircle size={16} />
            <span>{error}</span>
          </span>
          <button
            type="button"
            onClick={fetchResults}
            className="underline font-mono text-[11px] hover:text-rose-200"
          >
            Retry
          </button>
        </div>
      )}

      {/* GROUP-WISE RESULTS TAB (Workspace -> Round -> Group -> Members -> Marks) */}
      {activeTab === 'group-results' ? (
        <div className="space-y-6">
          {loadingGroups ? (
            <div className="py-16 text-center text-xs font-sans text-ink-muted bg-surface border border-hairline rounded-xl">
              Loading published group-wise results...
            </div>
          ) : (groupResultsData?.workspaces || []).length === 0 ? (
            <div className="py-16 text-center border border-dashed border-hairline rounded-xl bg-surface p-6">
              <Award size={28} className="mx-auto text-ink-muted mb-2" />
              <h3 className="text-sm font-semibold text-ink">No Published Group Results Yet</h3>
              <p className="text-xs text-ink-secondary mt-1">
                Published group-wise evaluation marks will appear here once released by faculty.
              </p>
            </div>
          ) : (
            (groupResultsData?.workspaces || []).map((ws) => (
              <section key={ws.workspace_id} className="bg-surface border border-hairline rounded-xl p-5 space-y-5">
                <div className="flex flex-wrap items-center justify-between gap-2 border-b border-hairline pb-3">
                  <div>
                    <div className="text-[11px] font-mono font-semibold text-accent">
                      {ws.workspace_id} · {ws.term}
                    </div>
                    <h2 className="text-base font-semibold text-ink">{ws.workspace_name}</h2>
                  </div>
                </div>

                {(ws.rounds || []).map((rnd) => (
                  <div key={rnd.round_id} className="border border-hairline rounded-xl overflow-hidden">
                    <div className="px-4 py-2.5 bg-subtle border-b border-hairline flex flex-wrap items-center justify-between gap-2">
                      <div className="flex items-center gap-2">
                        <span className="text-xs font-semibold text-ink">{rnd.round_title}</span>
                        <span className="text-[11px] font-mono text-accent font-semibold">
                          GROUP {String(rnd.group_id).padStart(2, '0')} — {rnd.group_name}
                        </span>
                      </div>
                      <span className="text-[11px] font-mono text-ink-muted">
                        Max Marks: {rnd.max_score}
                      </span>
                    </div>

                    <div className="overflow-x-auto">
                      <table className="w-full text-left text-xs">
                        <thead className="bg-sidebar border-b border-hairline text-ink-secondary font-mono text-[10px] uppercase">
                          <tr>
                            <th className="py-2.5 px-4">Roll Number</th>
                            <th className="py-2.5 px-4">Student Name</th>
                            <th className="py-2.5 px-4 text-right">Marks</th>
                            <th className="py-2.5 px-4">Status</th>
                            <th className="py-2.5 px-4 text-right">Details</th>
                          </tr>
                        </thead>
                        <tbody className="divide-y divide-hairline">
                          {(rnd.members || []).map((mem) => (
                            <tr key={mem.student_id} className={mem.is_self ? 'bg-accent-subtle/40' : 'hover:bg-subtle/40'}>
                              <td className="py-2.5 px-4 font-mono font-medium text-ink">{mem.roll_number}</td>
                              <td className="py-2.5 px-4 text-ink font-medium">
                                {mem.student_name}
                                {mem.is_self && (
                                  <span className="ml-2 text-[10px] font-mono px-1.5 py-0.5 rounded bg-accent-subtle text-accent border border-accent-border">
                                    You
                                  </span>
                                )}
                              </td>
                              <td className="py-2.5 px-4 text-right font-mono font-semibold text-ink">
                                {mem.score}/{mem.max_score}
                              </td>
                              <td className="py-2.5 px-4">
                                <span className="inline-flex px-2 py-0.5 rounded text-[10px] font-mono font-semibold bg-accent-subtle text-accent border border-accent-border">
                                  {mem.status}
                                </span>
                              </td>
                              <td className="py-2.5 px-4 text-right">
                                {mem.is_self && mem.result_entry_id ? (
                                  <button
                                    type="button"
                                    onClick={() => handleOpenDetail(mem.result_entry_id)}
                                    className="px-2.5 py-1 text-[11px] font-medium rounded bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950"
                                  >
                                    View Details
                                  </button>
                                ) : (
                                  <span className="text-[11px] text-ink-muted">—</span>
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                ))}
              </section>
            ))
          )}
        </div>
      ) : (
        <>
      {/* Workspace Tab Filter */}
      {!loading && workspaces.length > 1 && (
        <div
          role="tablist"
          aria-label="Filter results by workspace"
          className="flex items-center gap-2 overflow-x-auto pb-1 border-b border-vault-border/40"
        >
          <button
            type="button"
            role="tab"
            aria-selected={selectedWorkspaceId === 'ALL'}
            onClick={() => setSelectedWorkspaceId('ALL')}
            className={`px-3.5 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap transition-colors ${
              selectedWorkspaceId === 'ALL'
                ? 'bg-teal-500/15 text-teal-300 border border-teal-500/30'
                : 'text-slate-400 hover:text-slate-200 bg-vault-surface border border-vault-border/40'
            }`}
          >
            All Workspaces ({workspaces.length})
          </button>
          {workspaces.map((ws) => (
            <button
              key={ws.workspace_id}
              type="button"
              role="tab"
              aria-selected={selectedWorkspaceId === ws.workspace_id}
              onClick={() => setSelectedWorkspaceId(ws.workspace_id)}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium whitespace-nowrap transition-colors ${
                selectedWorkspaceId === ws.workspace_id
                  ? 'bg-teal-500/15 text-teal-300 border border-teal-500/30'
                  : 'text-slate-400 hover:text-slate-200 bg-vault-surface border border-vault-border/40'
              }`}
            >
              {ws.workspace_name}
            </button>
          ))}
        </div>
      )}

      {/* Main Workspace-Wise Results Section */}
      {loading ? (
        <div className="py-20 text-center text-xs font-mono text-slate-500 bg-vault-surface/40 rounded-2xl border border-vault-border/40">
          Loading authorized academic results...
        </div>
      ) : workspaces.length === 0 && flatResults.length === 0 ? (
        <div className="py-16 text-center border border-dashed border-vault-border/60 rounded-2xl bg-vault-canvas/50 p-6">
          <Award size={32} className="mx-auto text-slate-600 mb-3" />
          <h3 className="text-sm font-semibold text-slate-300 font-sans">
            No Workspaces or Results Found
          </h3>
          <p className="text-xs text-slate-500 font-sans max-w-sm mx-auto mt-1">
            You are not currently enrolled in any active course workspaces or no submissions have been evaluated yet.
          </p>
        </div>
      ) : (
        <div className="space-y-8">
          {visibleWorkspaces.map((ws) => {
            const roundItems =
              Array.isArray(ws.rounds) && ws.rounds.length > 0
                ? ws.rounds
                : (ws.results || []).map((r) => ({
                    ...r,
                    publication_status: 'PUBLISHED',
                  }));
            const hasPublished = (ws.published_rounds_count ?? ws.results?.length ?? 0) > 0;
            const weightedEarned = ws.weighted_earned ?? 0;
            const weightedPubMax = ws.weighted_published_max ?? 0;
            const totalLabel =
              ws.total_label ||
              (ws.has_pending_rounds
                ? 'Partial Total (Published Rounds Only)'
                : 'Final Weighted Total');

            return (
              <section
                key={ws.workspace_id}
                aria-label={`${ws.workspace_name} results`}
                data-testid={`workspace-results-${ws.workspace_id}`}
                className="bg-vault-surface border border-vault-border/60 rounded-2xl p-6 space-y-6 shadow-card-subtle"
              >
                {/* Workspace Header */}
                <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 border-b border-vault-border/40 pb-4">
                  <div className="space-y-1">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="px-2.5 py-0.5 rounded bg-teal-500/10 border border-teal-500/30 text-teal-300 font-mono text-xs font-semibold">
                        {ws.workspace_id}
                      </span>
                      <h2 className="text-lg font-bold text-white font-sans">
                        {ws.workspace_name}
                      </h2>
                      {ws.workspace_term && (
                        <span className="text-xs text-slate-400 font-mono bg-vault-canvas px-2 py-0.5 rounded border border-vault-border">
                          {ws.workspace_term}
                        </span>
                      )}
                    </div>
                    {ws.project_name && (
                      <div className="flex items-center gap-1.5 text-xs text-slate-300 font-sans pt-0.5">
                        <FolderGit2 size={14} className="text-teal-400" />
                        <span>
                          Project: <strong className="text-white font-medium">{ws.project_name}</strong>
                        </span>
                      </div>
                    )}
                  </div>

                  {/* Workspace-Specific Weighted Summary (Published Rounds Only) */}
                  {hasPublished ? (
                    <div className="flex items-center gap-4 bg-vault-canvas px-4 py-2.5 rounded-xl border border-vault-border shrink-0">
                      <div>
                        <span className="text-[10px] font-mono uppercase text-slate-400 block">
                          {totalLabel}
                        </span>
                        <div className="text-base font-bold font-mono text-white">
                          {weightedEarned.toFixed(2)}{' '}
                          <span className="text-xs text-slate-400 font-normal">
                            / {weightedPubMax.toFixed(1)}% weight
                          </span>
                        </div>
                      </div>
                      <div className="text-right border-l border-vault-border pl-3">
                        <span className="text-xs font-mono uppercase text-teal-400 block font-bold">
                          {(ws.percentage ?? 0).toFixed(1)}%
                        </span>
                        <span className="text-[10px] text-slate-400 font-mono">
                          {ws.published_rounds_count} of {ws.total_rounds_count || ws.published_rounds_count} published
                        </span>
                      </div>
                    </div>
                  ) : (
                    <span className="text-xs text-slate-400 font-mono bg-vault-canvas px-3 py-1.5 rounded-lg border border-vault-border/60">
                      Not yet published
                    </span>
                  )}
                </div>

                {/* Per-Round Breakdown */}
                {roundItems.length === 0 ? (
                  <div className="py-10 text-center border border-dashed border-vault-border/60 rounded-xl bg-vault-canvas/40 px-4">
                    <p className="text-xs font-semibold text-slate-300 font-sans">
                      No Evaluation Rounds Configured Yet
                    </p>
                    <p className="text-[11px] text-slate-500 font-sans max-w-md mx-auto mt-1">
                      Published marks and official feedback for {ws.workspace_name} will appear here once rounds are configured and released.
                    </p>
                  </div>
                ) : (
                  <div className="space-y-4">
                    {roundItems.map((res) => {
                      const isPublished = res.publication_status === 'PUBLISHED';

                      return (
                        <div
                          key={`${ws.workspace_id}-round-${res.round_id}`}
                          data-testid={`round-card-${res.round_id}`}
                          className={`p-5 rounded-xl border transition-all space-y-3 ${
                            isPublished
                              ? 'bg-vault-canvas/70 border-vault-border/60 hover:border-vault-border'
                              : 'bg-vault-canvas/40 border-vault-border/40'
                          }`}
                        >
                          <div className="flex flex-col md:flex-row md:items-center justify-between gap-3">
                            <div className="space-y-1 min-w-0">
                              <div className="flex items-center gap-2 flex-wrap">
                                <span className="px-2 py-0.5 rounded bg-teal-500/15 border border-teal-500/30 text-teal-300 font-sans text-xs font-semibold">
                                  Round {res.round_order}
                                </span>
                                <h3 className="text-sm font-bold text-white font-sans">
                                  {res.round_title}
                                </h3>
                                <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-vault-surface border border-vault-border text-slate-300">
                                  Weight: {res.weight ?? 20}%
                                </span>
                                <span className="text-[10px] font-mono px-2 py-0.5 rounded bg-vault-surface border border-vault-border text-slate-400">
                                  Max: {res.max_score} pts
                                </span>
                                {isPublished ? (
                                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-emerald-500/15 border border-emerald-500/30 text-emerald-300 font-mono text-[10px] font-bold uppercase">
                                    <span className="w-1.5 h-1.5 rounded-full bg-emerald-400" />
                                    Published
                                  </span>
                                ) : (
                                  <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded bg-slate-800 border border-slate-700 text-slate-400 font-mono text-[10px] font-semibold uppercase">
                                    <Lock size={10} />
                                    Not yet published
                                  </span>
                                )}
                              </div>

                              {res.criteria && (
                                <p className="text-xs text-slate-400 font-sans">
                                  <span className="text-slate-500 font-mono text-[10px] uppercase mr-1">
                                    Criteria:
                                  </span>
                                  {res.criteria}
                                </p>
                              )}

                              {isPublished && (
                                <div className="flex flex-wrap items-center gap-3 text-xs text-slate-400 font-sans">
                                  {res.released_at && (
                                    <span className="inline-flex items-center gap-1 text-[11px] text-slate-400 font-mono">
                                      <Calendar size={12} />
                                      Released {new Date(res.released_at).toLocaleDateString()}
                                    </span>
                                  )}
                                  {res.reviewer_name && (
                                    <span className="text-[11px] text-slate-400 font-mono">
                                      • Evaluated by:{' '}
                                      <strong className="text-slate-200 font-medium">
                                        {res.reviewer_name}
                                      </strong>
                                    </span>
                                  )}
                                </div>
                              )}
                            </div>

                            {/* Marks Obtained (ONLY for Published Rounds) */}
                            {isPublished ? (
                              <div className="flex items-center gap-3 self-end md:self-auto shrink-0">
                                <div className="text-right px-4 py-2 rounded-xl bg-vault-surface border border-vault-border/60">
                                  <span className="text-[10px] font-mono uppercase text-slate-400 block">
                                    Marks Obtained
                                  </span>
                                  <div className="text-sm font-bold font-mono text-white">
                                    {res.score}{' '}
                                    <span className="text-xs text-slate-400 font-normal">
                                      / {res.max_score}
                                    </span>
                                  </div>
                                  <div className="text-[10px] font-mono text-teal-400 font-semibold">
                                    Weighted: +{(res.weighted_contribution ?? 0).toFixed(2)} / {res.weight ?? 20}%
                                  </div>
                                </div>
                              </div>
                            ) : (
                              <div className="text-xs font-mono text-slate-500 shrink-0">
                                Awaiting publication
                              </div>
                            )}
                          </div>

                          {/* Authorized Faculty Feedback (Published Only) */}
                          {isPublished && res.feedback && (
                            <div className="mt-1 pt-3 border-t border-vault-border/50 text-xs font-sans">
                              <span className="text-[10px] font-mono uppercase text-teal-400 font-bold tracking-wider block mb-1">
                                Faculty Evaluation Remarks:
                              </span>
                              <p className="text-xs text-slate-200 leading-relaxed bg-vault-surface/60 p-3 rounded-lg border border-vault-border/40 whitespace-pre-wrap">
                                {res.feedback}
                              </p>
                            </div>
                          )}

                          {/* Result History (Published Only) */}
                          {isPublished && Array.isArray(res.history) && res.history.length > 0 && (
                            <div className="pt-2 border-t border-vault-border/40 space-y-1.5">
                              <span className="text-[10px] font-mono uppercase text-slate-400 inline-flex items-center gap-1">
                                <History size={11} />
                                Result History
                              </span>
                              <ul className="space-y-1 text-[11px] font-mono text-slate-400">
                                {res.history.map((h, idx) => (
                                  <li key={idx} className="flex flex-wrap items-center gap-2">
                                    <Clock size={10} className="text-slate-500 shrink-0" />
                                    <span className="text-slate-300">
                                      {h.event_type === 'CORRECTED'
                                        ? `Score adjusted (${h.old_score} → ${h.new_score})`
                                        : `Published (${h.new_score} marks)`}
                                    </span>
                                    {h.reason && h.event_type === 'CORRECTED' && (
                                      <span className="text-slate-400">— {h.reason}</span>
                                    )}
                                    {h.timestamp && (
                                      <span className="text-slate-500 ml-auto">
                                        {new Date(h.timestamp).toLocaleDateString()}
                                      </span>
                                    )}
                                  </li>
                                ))}
                              </ul>
                            </div>
                          )}
                        </div>
                      );
                    })}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}
        </>
      )}

      {/* Individual Evaluation Detail Modal */}
      {(detailData || detailError) && (
        <div className="fixed inset-0 z-50 bg-slate-950/75 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-surface border border-hairline rounded-xl w-full max-w-lg p-5 space-y-4 max-h-[88vh] overflow-y-auto">
            {loadingDetail ? (
              <div className="py-10 text-center text-xs text-ink-secondary">
                Loading evaluation details...
              </div>
            ) : detailError ? (
              <div className="space-y-3">
                <div className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-700 dark:text-rose-300 text-xs">
                  {detailError}
                </div>
                <div className="flex justify-end">
                  <button
                    type="button"
                    onClick={() => {
                      setDetailError(null);
                      setDetailData(null);
                    }}
                    className="px-3 py-1.5 text-xs text-ink-secondary hover:text-ink"
                  >
                    Close
                  </button>
                </div>
              </div>
            ) : (
              <>
                <div className="flex items-start justify-between border-b border-hairline pb-3">
                  <div>
                    <div className="text-[11px] font-mono text-accent">
                      {detailData.workspace_id} · {detailData.workspace_name}
                    </div>
                    <h3 className="text-base font-semibold text-ink mt-0.5">{detailData.round_title}</h3>
                    <div className="text-xs text-ink-secondary mt-0.5">
                      GROUP {String(detailData.group_id).padStart(2, '0')} — {detailData.group_name} · {detailData.roll_number} ({detailData.student_name})
                    </div>
                  </div>
                  <button
                    type="button"
                    onClick={() => setDetailData(null)}
                    className="text-xs text-ink-secondary hover:text-ink"
                  >
                    Close
                  </button>
                </div>

                <div className="grid grid-cols-3 gap-3">
                  <div className="p-3 rounded-lg bg-subtle border border-hairline">
                    <div className="text-[10px] font-mono uppercase text-ink-muted">Final Score</div>
                    <div className="text-lg font-mono font-bold text-ink mt-0.5">
                      {detailData.score}/{detailData.max_score}
                    </div>
                  </div>
                  <div className="p-3 rounded-lg bg-subtle border border-hairline">
                    <div className="text-[10px] font-mono uppercase text-ink-muted">Percentage</div>
                    <div className="text-lg font-mono font-bold text-accent mt-0.5">
                      {detailData.percentage}%
                    </div>
                  </div>
                  <div className="p-3 rounded-lg bg-subtle border border-hairline">
                    <div className="text-[10px] font-mono uppercase text-ink-muted">Published</div>
                    <div className="text-xs font-mono text-ink mt-1">
                      {detailData.published_at ? new Date(detailData.published_at).toLocaleDateString() : '—'}
                    </div>
                  </div>
                </div>

                {detailData.components?.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-xs font-semibold text-ink">Assessment Component Breakdown</div>
                    <div className="divide-y divide-hairline border border-hairline rounded-lg overflow-hidden">
                      {detailData.components.map((comp) => (
                        <div key={comp.component_id} className="px-3 py-2 flex items-center justify-between text-xs bg-canvas">
                          <div>
                            <span className="font-medium text-ink">{comp.component_name}</span>
                            <span className="ml-2 text-[10px] font-mono px-1.5 py-0.5 rounded bg-subtle text-ink-muted">
                              {comp.assessment_type === 'GROUP_SHARED' ? 'Group-Shared' : 'Individual'}
                            </span>
                          </div>
                          <span className="font-mono font-semibold text-ink">
                            {comp.score !== null && comp.score !== undefined ? `${comp.score}/${comp.max_score}` : '—'}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {detailData.feedback && (
                  <div className="space-y-1">
                    <div className="text-xs font-semibold text-ink">Faculty Feedback</div>
                    <p className="text-xs text-ink-secondary p-3 rounded-lg bg-subtle border border-hairline">
                      {detailData.feedback}
                    </p>
                  </div>
                )}

                {detailData.history?.length > 0 && (
                  <div className="space-y-2">
                    <div className="text-xs font-semibold text-ink">Correction & Publication History</div>
                    <div className="space-y-1.5">
                      {detailData.history.map((h, idx) => (
                        <div key={idx} className="p-2.5 rounded-lg bg-subtle border border-hairline text-xs">
                          <div className="flex justify-between font-mono text-[11px]">
                            <span className="font-semibold text-accent">{h.event_type}</span>
                            <span className="text-ink-muted">
                              {h.timestamp ? new Date(h.timestamp).toLocaleString() : ''}
                            </span>
                          </div>
                          <div className="text-ink-secondary mt-1">
                            {h.old_score !== null && h.old_score !== undefined
                              ? `${h.old_score} → ${h.new_score}`
                              : `Published Score: ${h.new_score}`}
                            {h.actor_name ? ` · by ${h.actor_name}` : ''}
                          </div>
                          {h.reason && <div className="text-ink-muted mt-0.5">{h.reason}</div>}
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
