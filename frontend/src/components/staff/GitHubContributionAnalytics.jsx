import React, { useState } from 'react';
import {
  AlertCircle,
  BarChart3,
  CheckCircle2,
  Clock,
  ExternalLink,
  GitBranch,
  Link2,
  RefreshCw,
  ShieldAlert,
  ShieldCheck,
  UserCheck,
  UserX,
  Users,
} from 'lucide-react';
import CommitDistributionChart from './CommitDistributionChart';

function formatSyncTimestamp(isoStr) {
  if (!isoStr) return 'Never synced';
  try {
    const dt = new Date(isoStr);
    if (Number.isNaN(dt.getTime())) return 'Never synced';
    return dt.toLocaleString();
  } catch {
    return 'Never synced';
  }
}

function getSyncBadge(status) {
  switch (status) {
    case 'SYNCED':
      return {
        label: 'Synced',
        classes: 'bg-emerald-500/10 text-emerald-300 border-emerald-500/30',
      };
    case 'EMPTY_REPO':
      return {
        label: 'Empty Repo',
        classes: 'bg-slate-500/10 text-slate-300 border-slate-500/30',
      };
    case 'RATE_LIMITED':
      return {
        label: 'Rate Limited',
        classes: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
      };
    case 'ACCESS_DENIED':
    case 'NOT_FOUND':
      return {
        label: status === 'ACCESS_DENIED' ? 'Access Denied' : 'Not Found',
        classes: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
      };
    case 'FAILED':
      return {
        label: 'Sync Failed',
        classes: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
      };
    default:
      return {
        label: 'Pending Sync',
        classes: 'bg-teal-500/10 text-teal-300 border-teal-500/30',
      };
  }
}

export const GitHubContributionAnalytics = ({
  analytics,
  loading = false,
  loadError = null,
  refreshing = false,
  refreshFeedback = null,
  onRetryLoad,
  onRefresh,
  onAssociateRepo,
  onMapContributor,
  onUnmapContributor,
}) => {
  const [repoInput, setRepoInput] = useState('');
  const [associatingRepo, setAssociatingRepo] = useState(false);
  const [repoFormError, setRepoFormError] = useState(null);

  const [mappingUserId, setMappingUserId] = useState(null);
  const [mappingLoginInput, setMappingLoginInput] = useState('');
  const [savingMapping, setSavingMapping] = useState(false);
  const [mappingError, setMappingError] = useState(null);

  const handleRepoSubmit = async (e) => {
    e.preventDefault();
    if (!repoInput.trim() || !onAssociateRepo) return;
    setAssociatingRepo(true);
    setRepoFormError(null);
    try {
      await onAssociateRepo(repoInput.trim());
      setRepoInput('');
    } catch (err) {
      setRepoFormError(err.message || 'Failed to connect GitHub repository.');
    } finally {
      setAssociatingRepo(false);
    }
  };

  const handleSaveMapping = async (e, userId) => {
    e.preventDefault();
    if (!mappingLoginInput.trim() || !onMapContributor) return;
    setSavingMapping(true);
    setMappingError(null);
    try {
      await onMapContributor({
        user_id: userId,
        github_username: mappingLoginInput.trim(),
      });
      setMappingUserId(null);
      setMappingLoginInput('');
    } catch (err) {
      setMappingError(err.message || 'Failed to verify GitHub username mapping.');
    } finally {
      setSavingMapping(false);
    }
  };

  const syncBadge = getSyncBadge(analytics?.sync_status);

  return (
    <section
      aria-label="GitHub Contribution Analytics"
      className="bg-[#11181C] p-6 rounded-xl border border-[#1B262E] space-y-6"
      data-testid="github-contribution-analytics"
    >
      {/* Section Header & Manual Refresh Control */}
      <div className="flex flex-col sm:flex-row justify-between items-start sm:items-center gap-4 border-b border-[#1B262E] pb-4">
        <div className="flex items-start gap-3">
          <div className="w-9 h-9 rounded-lg bg-teal-500/10 border border-teal-500/25 flex items-center justify-center text-teal-400 shrink-0 mt-0.5">
            <BarChart3 size={18} />
          </div>
          <div>
            <div className="flex items-center gap-2 flex-wrap">
              <h3 className="text-base font-bold text-slate-100 font-sans">
                GitHub Contribution Analytics
              </h3>
              {analytics?.has_repository && (
                <span
                  className={`text-[10px] font-mono px-2 py-0.5 rounded border uppercase ${syncBadge.classes}`}
                >
                  {syncBadge.label}
                </span>
              )}
            </div>
            <p className="text-xs text-slate-400 font-sans mt-0.5">
              Total commit distribution per contributor across the connected GitHub repository history.
            </p>
          </div>
        </div>

        <div className="flex items-center gap-2 shrink-0">
          {analytics?.repository?.repo_url && (
            <a
              href={analytics.repository.repo_url}
              target="_blank"
              rel="noreferrer"
              className="px-3 py-1.5 bg-[#0B0F12] hover:bg-[#162026] text-slate-300 font-mono text-xs rounded-lg border border-[#1B262E] transition-all flex items-center gap-1.5"
            >
              <GitBranch size={13} className="text-teal-400" />
              <span>{analytics.repository.full_name || 'Repository'}</span>
              <ExternalLink size={12} />
            </a>
          )}

          {analytics?.has_repository && onRefresh && (
            <button
              type="button"
              onClick={() => onRefresh(false)}
              disabled={refreshing || loading}
              className="px-3.5 py-1.5 bg-teal-500 hover:bg-teal-400 disabled:bg-teal-500/40 disabled:cursor-not-allowed text-slate-950 font-bold text-xs rounded-lg transition-all flex items-center gap-1.5"
            >
              <RefreshCw size={13} className={refreshing ? 'animate-spin' : ''} />
              <span>{refreshing ? 'Refreshing...' : 'Refresh Analytics'}</span>
            </button>
          )}
        </div>
      </div>

      {/* Refresh Feedback Banner */}
      {refreshFeedback && (
        <div
          role="status"
          className={`p-3.5 rounded-lg border text-xs flex items-center gap-2.5 ${
            refreshFeedback.type === 'success'
              ? 'bg-emerald-500/10 border-emerald-500/30 text-emerald-300'
              : 'bg-rose-500/10 border-rose-500/30 text-rose-300'
          }`}
        >
          {refreshFeedback.type === 'success' ? (
            <CheckCircle2 size={15} className="shrink-0" />
          ) : (
            <AlertCircle size={15} className="shrink-0" />
          )}
          <span>{refreshFeedback.message}</span>
        </div>
      )}

      {/* State 1: Loading */}
      {loading && (
        <div
          className="py-14 flex flex-col items-center justify-center gap-3 bg-[#0B0F12] rounded-xl border border-[#1B262E]"
          data-testid="analytics-loading"
        >
          <div className="w-7 h-7 rounded-full border-2 border-teal-500/20 border-t-teal-400 animate-spin" />
          <span className="text-xs font-mono text-slate-400">
            Loading GitHub contribution analytics...
          </span>
        </div>
      )}

      {/* State 2: Endpoint Load Error */}
      {!loading && loadError && (
        <div
          className="p-5 rounded-xl bg-rose-500/10 border border-rose-500/25 text-rose-300 text-xs flex flex-col sm:flex-row sm:items-center justify-between gap-3"
          data-testid="analytics-load-error"
        >
          <div className="flex items-start gap-2.5">
            <AlertCircle size={16} className="shrink-0 mt-0.5" />
            <div>
              <p className="font-semibold text-rose-200">Unable to Load Contribution Analytics</p>
              <p className="mt-0.5 text-rose-300/90">{loadError}</p>
            </div>
          </div>
          {(onRetryLoad || onRefresh) && (
            <button
              type="button"
              onClick={() => (onRetryLoad ? onRetryLoad() : onRefresh(false))}
              disabled={refreshing || loading}
              className="px-3 py-1.5 rounded-lg bg-rose-500/20 hover:bg-rose-500/30 text-rose-200 font-mono text-xs shrink-0"
            >
              Retry
            </button>
          )}
        </div>
      )}

      {/* State 3: No GitHub Repository Connected */}
      {!loading && !loadError && analytics && !analytics.has_repository && (
        <div
          className="p-8 rounded-xl bg-[#0B0F12] border border-dashed border-[#1B262E] text-center space-y-4"
          data-testid="analytics-no-repo"
        >
          <div className="w-11 h-11 rounded-xl bg-slate-800/80 border border-[#1B262E] flex items-center justify-center text-slate-400 mx-auto">
            <Link2 size={20} />
          </div>
          <div className="space-y-1">
            <h4 className="text-sm font-bold text-slate-200">No GitHub Repository Connected</h4>
            <p className="text-xs text-slate-400 max-w-md mx-auto">
              This project does not have a connected GitHub repository yet. Associate a GitHub repository URL below or wait for the student team to link one.
            </p>
          </div>

          {onAssociateRepo && (
            <form onSubmit={handleRepoSubmit} className="max-w-md mx-auto space-y-2 pt-1">
              <div className="flex gap-2">
                <input
                  type="text"
                  value={repoInput}
                  onChange={(e) => setRepoInput(e.target.value)}
                  placeholder="https://github.com/owner/repository"
                  className="flex-1 px-3 py-2 rounded-lg bg-[#11181C] border border-[#1B262E] text-xs text-slate-100 font-mono focus:outline-none focus:border-teal-500"
                  required
                />
                <button
                  type="submit"
                  disabled={associatingRepo || !repoInput.trim()}
                  className="px-4 py-2 rounded-lg bg-teal-500 hover:bg-teal-400 disabled:opacity-50 text-slate-950 font-bold text-xs transition-all shrink-0"
                >
                  {associatingRepo ? 'Connecting...' : 'Connect Repo'}
                </button>
              </div>
              {repoFormError && (
                <p className="text-xs text-rose-400 text-left font-sans">{repoFormError}</p>
              )}
            </form>
          )}
        </div>
      )}

      {/* Repository Connected States */}
      {!loading && !loadError && analytics && analytics.has_repository && (
        <div className="space-y-6">
          {/* Rate Limit / Access Denied / Not Found / Sync Error Banners */}
          {analytics.sync_status === 'RATE_LIMITED' && (
            <div
              className="p-4 rounded-xl bg-amber-500/10 border border-amber-500/30 text-amber-200 text-xs flex items-start gap-3"
              data-testid="analytics-rate-limit"
            >
              <AlertCircle size={16} className="text-amber-400 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <p className="font-bold text-amber-300">GitHub API Rate Limit Reached</p>
                <p className="text-amber-200/90">
                  {analytics.sync_error || 'GitHub API rate limit was exceeded during synchronization. Please wait for reset or configure a server token and click Refresh Analytics.'}
                </p>
              </div>
            </div>
          )}

          {(analytics.sync_status === 'ACCESS_DENIED' || analytics.sync_status === 'NOT_FOUND') && (
            <div
              className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-200 text-xs flex items-start gap-3"
              data-testid="analytics-inaccessible"
            >
              <ShieldAlert size={16} className="text-rose-400 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <p className="font-bold text-rose-300">
                  {analytics.sync_status === 'ACCESS_DENIED'
                    ? 'Repository Inaccessible or Private Without Valid Access'
                    : 'Connected GitHub Repository Not Found'}
                </p>
                <p className="text-rose-200/90">
                  {analytics.sync_error || 'Unable to access this GitHub repository. Verify that the repository exists and is public or accessible to configured credentials.'}
                </p>
              </div>
            </div>
          )}

          {analytics.sync_status === 'FAILED' && (
            <div
              className="p-4 rounded-xl bg-rose-500/10 border border-rose-500/30 text-rose-200 text-xs flex items-start gap-3"
              data-testid="analytics-sync-failed"
            >
              <AlertCircle size={16} className="text-rose-400 shrink-0 mt-0.5" />
              <div className="space-y-1">
                <p className="font-bold text-rose-300">
                  {analytics.sync_error_code === 'INCOMPLETE_PAGINATION'
                    ? 'Repository History Too Large'
                    : 'Synchronization Failure'}
                </p>
                <p className="text-rose-200/90">
                  {analytics.sync_error || 'Failed to synchronize repository commit history. Click Refresh Analytics to retry.'}
                </p>
              </div>
            </div>
          )}

          {/* Summary Information Cards */}
          <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
            <div className="p-4 rounded-xl bg-[#0B0F12] border border-[#1B262E] space-y-1">
              <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400">
                Total Repository Commits
              </div>
              <div className="text-2xl font-bold font-mono text-slate-100" data-testid="summary-total-commits">
                {analytics.total_commits}
              </div>
            </div>

            <div className="p-4 rounded-xl bg-[#0B0F12] border border-[#1B262E] space-y-1">
              <div className="text-[10px] font-mono uppercase tracking-wider text-teal-400 flex items-center gap-1">
                <UserCheck size={12} />
                <span>Identified Contributors</span>
              </div>
              <div className="text-2xl font-bold font-mono text-teal-400" data-testid="summary-identified-contributors">
                {analytics.identified_contributors_count}
              </div>
            </div>

            <div className="p-4 rounded-xl bg-[#0B0F12] border border-[#1B262E] space-y-1">
              <div className="text-[10px] font-mono uppercase tracking-wider text-amber-400 flex items-center gap-1">
                <UserX size={12} />
                <span>Unmapped Contributors</span>
              </div>
              <div className="text-2xl font-bold font-mono text-amber-400" data-testid="summary-unmapped-contributors">
                {analytics.unmapped_contributors_count}
              </div>
            </div>

            <div className="p-4 rounded-xl bg-[#0B0F12] border border-[#1B262E] space-y-1">
              <div className="text-[10px] font-mono uppercase tracking-wider text-slate-400 flex items-center gap-1">
                <Clock size={12} />
                <span>Last Synchronization</span>
              </div>
              <div className="text-xs font-mono font-semibold text-slate-200 pt-1" data-testid="summary-last-synced">
                {formatSyncTimestamp(analytics.last_synced_at)}
              </div>
            </div>
          </div>

          {/* Chart Area or Empty Commits State */}
          {analytics.total_commits === 0 || !analytics.contributors?.length ? (
            <div
              className="p-10 rounded-xl bg-[#0B0F12] border border-dashed border-[#1B262E] text-center space-y-2"
              data-testid="analytics-no-commits"
            >
              <GitBranch size={24} className="mx-auto text-slate-500" />
              <p className="text-sm font-semibold text-slate-300">
                No Commits Found in Repository
              </p>
              <p className="text-xs text-slate-500 max-w-md mx-auto">
                {analytics.sync_status === 'SYNCED' || analytics.sync_status === 'EMPTY_REPO'
                  ? 'The connected GitHub repository currently has 0 commits on its default branch.'
                  : 'No commit records have been persisted yet. Click Refresh Analytics to synchronize commit history.'}
              </p>
            </div>
          ) : (
            <div className="space-y-2">
              <CommitDistributionChart contributors={analytics.contributors} />
              <p className="text-[11px] font-mono text-slate-500" data-testid="counting-rule-note">
                Counting rule: {analytics.counting_rule || 'Default branch history (includes merge commits; excludes automated [bot] accounts).'}
              </p>
            </div>
          )}

          {/* Contributor Breakdown & Verified Team Identity Mapping */}
          <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
            {/* Repository Contributors Table */}
            <div className="p-4 rounded-xl bg-[#0B0F12] border border-[#1B262E] space-y-3">
              <div className="flex items-center justify-between">
                <h4 className="text-xs font-mono uppercase tracking-wider text-slate-300 font-semibold">
                  Repository Contributors ({analytics.contributors?.length || 0})
                </h4>
              </div>

              {(!analytics.contributors || analytics.contributors.length === 0) ? (
                <p className="text-xs text-slate-500 py-4 text-center font-mono">
                  No contributor activity recorded.
                </p>
              ) : (
                <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                  {analytics.contributors.map((c) => (
                    <div
                      key={c.contributor_key}
                      className="p-3 rounded-lg bg-[#11181C] border border-[#1B262E] flex items-center justify-between gap-3 text-xs"
                    >
                      <div className="flex items-center gap-2.5 min-w-0">
                        {c.avatar_url ? (
                          <img
                            src={c.avatar_url}
                            alt={c.display_name}
                            className="w-7 h-7 rounded-full border border-[#1B262E] shrink-0"
                          />
                        ) : (
                          <div className="w-7 h-7 rounded-full bg-[#162026] border border-[#1B262E] flex items-center justify-center text-[11px] font-mono font-bold text-teal-400 shrink-0">
                            {(c.display_name || '?').replace(/^@/, '').charAt(0).toUpperCase()}
                          </div>
                        )}
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="font-semibold text-slate-200 truncate">
                              {c.display_name}
                            </span>
                            {c.is_mapped ? (
                              <span className="text-[10px] font-mono px-1.5 py-0.2 rounded bg-teal-500/15 text-teal-300 border border-teal-500/30">
                                Verified Member
                              </span>
                            ) : (
                              <span className="text-[10px] font-mono px-1.5 py-0.2 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30">
                                Unmapped
                              </span>
                            )}
                          </div>
                          <div className="text-[11px] font-mono text-slate-400 truncate">
                            {c.github_login ? `@${c.github_login}` : c.author_email || 'No GitHub login'}
                            {c.is_mapped && c.member?.email ? ` • ${c.member.email}` : ''}
                          </div>
                          <div className="mt-1.5 w-full h-1 rounded-full bg-[#0B0F12] overflow-hidden">
                            <div
                              className={`h-full rounded-full ${c.is_mapped ? 'bg-teal-400' : 'bg-amber-400'}`}
                              style={{ width: `${Math.min(100, Math.max(2, Number(c.percentage) || 0))}%` }}
                            />
                          </div>
                        </div>
                      </div>

                      <div className="text-right font-mono shrink-0">
                        <div className="font-bold text-slate-100">{c.commit_count}</div>
                        <div className="text-[10px] text-slate-500">{c.percentage}%</div>
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </div>

            {/* Verified NexaVault Team Member Mapping */}
            <div className="p-4 rounded-xl bg-[#0B0F12] border border-[#1B262E] space-y-3">
              <div className="flex items-center justify-between gap-2">
                <h4 className="text-xs font-mono uppercase tracking-wider text-slate-300 font-semibold flex items-center gap-1.5">
                  <Users size={13} className="text-teal-400" />
                  <span>Team Member Verification</span>
                </h4>
                <span className="text-[10px] font-mono text-slate-500">
                  Explicit verification only
                </span>
              </div>

              {mappingError && (
                <div className="p-2.5 rounded bg-rose-500/10 border border-rose-500/25 text-rose-300 text-xs">
                  {mappingError}
                </div>
              )}

              <div className="space-y-2 max-h-72 overflow-y-auto pr-1">
                {(analytics.team_members || []).map((tm) => {
                  const isEditingThis = mappingUserId === tm.user_id;
                  return (
                    <div
                      key={tm.user_id}
                      className="p-3 rounded-lg bg-[#11181C] border border-[#1B262E] space-y-2 text-xs"
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="min-w-0">
                          <div className="flex items-center gap-1.5 flex-wrap">
                            <span className="font-semibold text-slate-200 truncate">{tm.full_name}</span>
                            {tm.is_verified_mapping ? (
                              <span className="inline-flex items-center gap-1 text-[10px] font-mono px-1.5 py-0.2 rounded bg-emerald-500/10 text-emerald-300 border border-emerald-500/25">
                                <ShieldCheck size={10} />
                                @{tm.github_username}
                              </span>
                            ) : (
                              <span className="text-[10px] font-mono px-1.5 py-0.2 rounded bg-slate-800 text-slate-400 border border-slate-700">
                                Not Linked
                              </span>
                            )}
                          </div>
                          <div className="text-[10px] font-mono text-slate-500 truncate">
                            {tm.email} • {tm.commit_count} commits
                          </div>
                        </div>

                        {onMapContributor && (
                          <div className="flex items-center gap-1.5 shrink-0">
                            <button
                              type="button"
                              onClick={() => {
                                setMappingError(null);
                                if (isEditingThis) {
                                  setMappingUserId(null);
                                  setMappingLoginInput('');
                                } else {
                                  setMappingUserId(tm.user_id);
                                  setMappingLoginInput(tm.github_username || '');
                                }
                              }}
                              className="px-2 py-1 rounded bg-[#0B0F12] hover:bg-[#162026] border border-[#1B262E] text-[11px] font-mono text-teal-300"
                            >
                              {isEditingThis ? 'Cancel' : tm.is_verified_mapping ? 'Edit' : 'Verify GitHub'}
                            </button>
                            {tm.is_verified_mapping && tm.mapping_source === 'project_mapping' && onUnmapContributor && (
                              <button
                                type="button"
                                onClick={() => onUnmapContributor(tm.user_id)}
                                className="px-2 py-1 rounded bg-rose-500/10 hover:bg-rose-500/20 border border-rose-500/25 text-[11px] font-mono text-rose-300"
                              >
                                Unlink
                              </button>
                            )}
                          </div>
                        )}
                      </div>

                      {isEditingThis && (
                        <form onSubmit={(e) => handleSaveMapping(e, tm.user_id)} className="flex gap-2 pt-1">
                          <input
                            type="text"
                            value={mappingLoginInput}
                            onChange={(e) => setMappingLoginInput(e.target.value)}
                            placeholder="GitHub username (e.g. octocat)"
                            className="flex-1 px-2.5 py-1.5 rounded bg-[#0B0F12] border border-[#1B262E] text-xs font-mono text-slate-100 focus:outline-none focus:border-teal-500"
                            required
                          />
                          <button
                            type="submit"
                            disabled={savingMapping || !mappingLoginInput.trim()}
                            className="px-3 py-1.5 rounded bg-teal-500 hover:bg-teal-400 disabled:opacity-50 text-slate-950 font-bold text-xs"
                          >
                            {savingMapping ? 'Saving...' : 'Save'}
                          </button>
                        </form>
                      )}
                    </div>
                  );
                })}
                {(!analytics.team_members || analytics.team_members.length === 0) && (
                  <p className="text-xs text-slate-500 py-4 text-center font-mono">
                    No active team members found for this project.
                  </p>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </section>
  );
};

export default GitHubContributionAnalytics;
