import React, { useEffect, useState, useCallback } from 'react';
import {
  AlertCircle,
  ArrowRight,
  Bell,
  Calendar,
  Clock,
  Pin,
  RefreshCw,
} from 'lucide-react';
import { workspaceApi } from '../../api/workspaceApi';

function formatDashboardDateTime(isoStr) {
  if (!isoStr) return 'N/A';
  const dt = new Date(isoStr);
  if (Number.isNaN(dt.getTime())) return 'N/A';
  return dt.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

export const DashboardDeadlinesWidget = ({
  role = 'student',
  onSelectDeadline,
  onViewAll,
  limit = 5,
}) => {
  const [items, setItems] = useState([]);
  const [totalCount, setTotalCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const loadDeadlines = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await workspaceApi.getDashboardDeadlines(limit);
      setItems(Array.isArray(res?.items) ? res.items : []);
      setTotalCount(typeof res?.total_count === 'number' ? res.total_count : 0);
    } catch (err) {
      setError(err?.message || 'Unable to load review round deadlines.');
    } finally {
      setLoading(false);
    }
  }, [limit]);

  useEffect(() => {
    loadDeadlines();
  }, [loadDeadlines]);

  return (
    <section
      aria-label="Upcoming Review Deadlines"
      data-testid="dashboard-deadlines-widget"
      className="bg-[#11181C] border border-[#1B262E] rounded-lg p-5 space-y-3 font-sans"
    >
      <div className="flex items-center justify-between border-b border-[#1B262E] pb-3 gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Calendar size={15} className="text-teal-400 shrink-0" />
          <div className="min-w-0">
            <h3 className="font-semibold text-slate-100 text-sm truncate">
              Upcoming Deadlines
            </h3>
            <p className="text-[11px] text-slate-400 truncate">
              {totalCount > 0
                ? `${totalCount} open review ${totalCount === 1 ? 'round' : 'rounds'} · soonest first`
                : 'Open review rounds across your workspaces'}
            </p>
          </div>
        </div>
        {onViewAll && (
          <button
            type="button"
            onClick={onViewAll}
            className="text-xs text-teal-400 hover:text-teal-300 font-medium inline-flex items-center gap-1 shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-400/50 rounded"
          >
            <span>View all</span>
            <ArrowRight size={13} />
          </button>
        )}
      </div>

      {loading ? (
        <div className="py-6 flex items-center justify-center gap-2 text-xs text-slate-400 font-mono">
          <div className="w-3.5 h-3.5 rounded-full border-2 border-teal-500/20 border-t-teal-400 animate-spin" />
          <span>Loading deadlines...</span>
        </div>
      ) : error ? (
        <div
          role="alert"
          className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center justify-between gap-2"
        >
          <span className="inline-flex items-center gap-1.5 min-w-0">
            <AlertCircle size={14} className="shrink-0" />
            <span className="truncate">{error}</span>
          </span>
          <button
            type="button"
            onClick={loadDeadlines}
            className="px-2.5 py-1 rounded bg-rose-500/20 hover:bg-rose-500/30 text-rose-200 font-medium shrink-0 inline-flex items-center gap-1"
          >
            <RefreshCw size={11} />
            <span>Retry</span>
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="py-6 text-center text-xs text-slate-400">
          No open review-round deadlines right now.
        </div>
      ) : (
        <ul className="space-y-2">
          {items.map((item) => {
            const isOverdue = Boolean(
              item.is_overdue || (item.due_date && new Date(item.due_date).getTime() < Date.now())
            );
            return (
              <li key={`${item.workspace_id}-${item.round_id}`}>
                <button
                  type="button"
                  onClick={() => onSelectDeadline && onSelectDeadline(item)}
                  className={`w-full text-left px-3 py-2.5 rounded-md border transition-colors flex flex-col sm:flex-row sm:items-center justify-between gap-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-400/50 ${
                    isOverdue
                      ? 'bg-rose-950/20 hover:bg-rose-950/35 border-rose-500/30'
                      : 'bg-[#0E1317] hover:bg-[#161F26] border-[#1B262E]'
                  }`}
                >
                  <div className="min-w-0 space-y-0.5">
                    <div className="flex items-center gap-2 flex-wrap">
                      <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-[#161F26] text-slate-300 border border-[#1B262E]">
                        R{item.order_index}
                      </span>
                      <span className="text-xs font-semibold text-slate-100 truncate">
                        {item.round_title}
                      </span>
                      {isOverdue && (
                        <span className="text-[10px] font-mono font-semibold px-1.5 py-0.5 rounded bg-rose-500/20 text-rose-300 border border-rose-500/40 uppercase">
                          Overdue
                        </span>
                      )}
                      {role === 'student' && item.submission_status && (
                        <span className="text-[10px] font-mono px-1.5 py-0.5 rounded bg-teal-500/10 text-teal-300 border border-teal-500/30">
                          {item.submission_status.replace(/_/g, ' ')}
                        </span>
                      )}
                    </div>
                    <div className="text-[11px] text-slate-400 truncate">
                      {item.workspace_name} ({item.workspace_id}) · {item.max_score} pts
                    </div>
                  </div>

                  <div className="flex items-center gap-1.5 text-[11px] font-mono shrink-0">
                    <Clock size={12} className={isOverdue ? 'text-rose-400' : 'text-teal-400'} />
                    <span className={isOverdue ? 'text-rose-300 font-semibold' : 'text-slate-300'}>
                      {formatDashboardDateTime(item.due_date)}
                    </span>
                  </div>
                </button>
              </li>
            );
          })}
        </ul>
      )}
    </section>
  );
};

export const DashboardNoticesWidget = ({
  onSelectNotice,
  onViewAll,
  limit = 5,
}) => {
  const [items, setItems] = useState([]);
  const [totalCount, setTotalCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const loadNotices = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await workspaceApi.getDashboardNotices(limit);
      const nowMs = Date.now();
      const rawItems = Array.isArray(res?.items) ? res.items : [];
      const activeItems = rawItems.filter(
        (n) => !n.expires_at || new Date(n.expires_at).getTime() > nowMs
      );
      setItems(activeItems);
      setTotalCount(typeof res?.total_count === 'number' ? res.total_count : activeItems.length);
    } catch (err) {
      setError(err?.message || 'Unable to load workspace notices.');
    } finally {
      setLoading(false);
    }
  }, [limit]);

  useEffect(() => {
    loadNotices();
  }, [loadNotices]);

  return (
    <section
      aria-label="Workspace Notices"
      data-testid="dashboard-notices-widget"
      className="bg-[#11181C] border border-[#1B262E] rounded-lg p-5 space-y-3 font-sans"
    >
      <div className="flex items-center justify-between border-b border-[#1B262E] pb-3 gap-2">
        <div className="flex items-center gap-2 min-w-0">
          <Bell size={15} className="text-teal-400 shrink-0" />
          <div className="min-w-0">
            <h3 className="font-semibold text-slate-100 text-sm truncate">
              Pinned & Active Notices
            </h3>
            <p className="text-[11px] text-slate-400 truncate">
              {totalCount > 0
                ? `${totalCount} active ${totalCount === 1 ? 'announcement' : 'announcements'} · pinned first`
                : 'Workspace announcements (24h lifecycle)'}
            </p>
          </div>
        </div>
        {onViewAll && (
          <button
            type="button"
            onClick={onViewAll}
            className="text-xs text-teal-400 hover:text-teal-300 font-medium inline-flex items-center gap-1 shrink-0 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-400/50 rounded"
          >
            <span>View all</span>
            <ArrowRight size={13} />
          </button>
        )}
      </div>

      {loading ? (
        <div className="py-6 flex items-center justify-center gap-2 text-xs text-slate-400 font-mono">
          <div className="w-3.5 h-3.5 rounded-full border-2 border-teal-500/20 border-t-teal-400 animate-spin" />
          <span>Loading notices...</span>
        </div>
      ) : error ? (
        <div
          role="alert"
          className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center justify-between gap-2"
        >
          <span className="inline-flex items-center gap-1.5 min-w-0">
            <AlertCircle size={14} className="shrink-0" />
            <span className="truncate">{error}</span>
          </span>
          <button
            type="button"
            onClick={loadNotices}
            className="px-2.5 py-1 rounded bg-rose-500/20 hover:bg-rose-500/30 text-rose-200 font-medium shrink-0 inline-flex items-center gap-1"
          >
            <RefreshCw size={11} />
            <span>Retry</span>
          </button>
        </div>
      ) : items.length === 0 ? (
        <div className="py-6 text-center text-xs text-slate-400">
          No active workspace notices right now.
        </div>
      ) : (
        <ul className="space-y-2">
          {items.map((notice) => (
            <li key={notice.id}>
              <button
                type="button"
                onClick={() => onSelectNotice && onSelectNotice(notice)}
                className={`w-full text-left px-3 py-2.5 rounded-md border transition-colors flex flex-col sm:flex-row sm:items-center justify-between gap-2 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-teal-400/50 ${
                  notice.is_pinned
                    ? 'bg-teal-950/20 hover:bg-teal-950/35 border-teal-500/30'
                    : 'bg-[#0E1317] hover:bg-[#161F26] border-[#1B262E]'
                }`}
              >
                <div className="min-w-0 space-y-0.5">
                  <div className="flex items-center gap-2 flex-wrap">
                    {notice.is_pinned && (
                      <span className="inline-flex items-center gap-1 text-[10px] font-mono font-semibold text-teal-300 bg-teal-500/15 px-1.5 py-0.5 rounded border border-teal-500/30 uppercase">
                        <Pin size={10} />
                        <span>Pinned</span>
                      </span>
                    )}
                    <span className="text-xs font-semibold text-slate-100 truncate">
                      {notice.title}
                    </span>
                  </div>
                  <div className="text-[11px] text-slate-400 truncate">
                    {notice.workspace_name} ({notice.workspace_id}) · {notice.author_name}
                  </div>
                </div>

                <div className="text-[11px] font-mono text-slate-400 shrink-0">
                  {notice.expires_at
                    ? `Expires ${formatDashboardDateTime(notice.expires_at)}`
                    : formatDashboardDateTime(notice.created_at)}
                </div>
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
};
