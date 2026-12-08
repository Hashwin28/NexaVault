import React, { useCallback, useEffect, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Clock,
  ExternalLink,
  History,
  MessageSquare,
  RefreshCw,
  Send,
} from 'lucide-react';
import { projectApi } from '../../api/projectApi';

export const MILESTONE_STATUS_META = {
  BLOCKED: {
    label: 'Blocked',
    badgeClass: 'bg-rose-500/15 text-rose-300 border-rose-500/30',
  },
  IN_PROGRESS: {
    label: 'In Progress',
    badgeClass: 'bg-amber-500/15 text-amber-300 border-amber-500/30',
  },
  READY_FOR_REVIEW: {
    label: 'Ready for Review',
    badgeClass: 'bg-emerald-500/15 text-emerald-300 border-emerald-500/30',
  },
};

export function getMilestoneStatusMeta(status) {
  return MILESTONE_STATUS_META[status] || MILESTONE_STATUS_META.IN_PROGRESS;
}

function formatRoleBadge(role) {
  const lower = (role || 'student').toLowerCase();
  if (lower === 'staff' || lower === 'teacher') {
    return {
      label: 'Staff',
      classes: 'bg-teal-500/15 text-teal-300 border-teal-500/30',
    };
  }
  return {
    label: 'Student',
    classes: 'bg-slate-700/40 text-slate-300 border-slate-600/40',
  };
}

function formatTimestamp(iso) {
  if (!iso) return '';
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return '';
  return dt.toLocaleString([], {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  });
}

const PAGE_SIZE = 15;
const MAX_MSG_LEN = 2000;

export const ProjectFeedbackThread = ({
  projectId,
  initialMilestoneStatus = 'IN_PROGRESS',
  onStatusChanged,
}) => {
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [milestoneStatus, setMilestoneStatus] = useState(initialMilestoneStatus || 'IN_PROGRESS');

  const [loading, setLoading] = useState(true);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const [error, setError] = useState(null);

  const [newMessage, setNewMessage] = useState('');
  const [newLink, setNewLink] = useState('');
  const [posting, setPosting] = useState(false);
  const [formError, setFormError] = useState(null);

  const [replyDrafts, setReplyDrafts] = useState({});
  const [replyingId, setReplyingId] = useState(null);
  const [updatingStatus, setUpdatingStatus] = useState(false);

  useEffect(() => {
    setMilestoneStatus(initialMilestoneStatus || 'IN_PROGRESS');
  }, [initialMilestoneStatus, projectId]);

  const loadInitialThread = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError(null);
    try {
      const res = await projectApi.getThread(projectId, { limit: PAGE_SIZE, offset: 0 });
      setItems(Array.isArray(res?.items) ? res.items : []);
      setTotal(typeof res?.total === 'number' ? res.total : 0);
      setHasMore(Boolean(res?.has_more));
      if (res?.milestone_status) {
        setMilestoneStatus(res.milestone_status);
      }
    } catch (err) {
      setError(err?.message || 'Failed to load project feedback thread.');
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    loadInitialThread();
  }, [loadInitialThread]);

  const handleLoadEarlier = async () => {
    if (!projectId || loadingEarlier || !hasMore) return;
    setLoadingEarlier(true);
    setFormError(null);
    try {
      const res = await projectApi.getThread(projectId, {
        limit: PAGE_SIZE,
        offset: items.length,
      });
      const older = Array.isArray(res?.items) ? res.items : [];
      setItems((prev) => {
        const existingIds = new Set(prev.map((x) => x.id));
        const uniqueOlder = older.filter((x) => !existingIds.has(x.id));
        return [...uniqueOlder, ...prev];
      });
      setHasMore(Boolean(res?.has_more));
    } catch (err) {
      setFormError(err?.message || 'Failed to load earlier messages.');
    } finally {
      setLoadingEarlier(false);
    }
  };

  const handleStatusChange = async (nextStatus) => {
    if (!projectId || updatingStatus || nextStatus === milestoneStatus) return;
    setUpdatingStatus(true);
    setFormError(null);
    try {
      const res = await projectApi.updateMilestoneStatus(projectId, nextStatus);
      const updatedStatus = res?.milestone_status || nextStatus;
      setMilestoneStatus(updatedStatus);
      if (res?.event) {
        setItems((prev) => [...prev, res.event]);
        setTotal((prev) => prev + 1);
      }
      if (onStatusChanged) {
        onStatusChanged(updatedStatus);
      }
    } catch (err) {
      setFormError(err?.message || 'Failed to update milestone status.');
    } finally {
      setUpdatingStatus(false);
    }
  };

  const handlePostMessage = async (e) => {
    e.preventDefault();
    const trimmed = newMessage.trim();
    if (!trimmed) {
      setFormError('Message cannot be empty.');
      return;
    }
    if (trimmed.length > MAX_MSG_LEN) {
      setFormError(`Message cannot exceed ${MAX_MSG_LEN} characters.`);
      return;
    }
    const trimmedLink = newLink.trim();
    if (trimmedLink && !/^https?:\/\//i.test(trimmedLink)) {
      setFormError('Reference link must start with http:// or https://.');
      return;
    }

    setPosting(true);
    setFormError(null);
    try {
      const created = await projectApi.postUpdate(projectId, {
        content: trimmed,
        ...(trimmedLink ? { link: trimmedLink } : {}),
      });
      setItems((prev) => [...prev, created]);
      setTotal((prev) => prev + 1);
      setNewMessage('');
      setNewLink('');
    } catch (err) {
      setFormError(err?.message || 'Failed to post message.');
    } finally {
      setPosting(false);
    }
  };

  const handlePostReply = async (e, updateId) => {
    e.preventDefault();
    const trimmed = (replyDrafts[updateId] || '').trim();
    if (!trimmed) {
      setFormError('Reply cannot be empty.');
      return;
    }
    if (trimmed.length > MAX_MSG_LEN) {
      setFormError(`Reply cannot exceed ${MAX_MSG_LEN} characters.`);
      return;
    }

    setReplyingId(updateId);
    setFormError(null);
    try {
      const comment = await projectApi.postComment(projectId, updateId, { content: trimmed });
      setItems((prev) =>
        prev.map((item) =>
          item.id === updateId
            ? { ...item, comments: [...(item.comments || []), comment] }
            : item
        )
      );
      setReplyDrafts((prev) => ({ ...prev, [updateId]: '' }));
    } catch (err) {
      setFormError(err?.message || 'Failed to post reply.');
    } finally {
      setReplyingId(null);
    }
  };

  const statusMeta = getMilestoneStatusMeta(milestoneStatus);

  return (
    <section
      aria-label="Mentor-Student Feedback Thread"
      data-testid="project-feedback-thread"
      className="bg-[#11181C] p-5 sm:p-6 rounded-xl border border-[#1B262E] space-y-4 font-sans"
    >
      {/* Header + Milestone Status Controls */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3 border-b border-[#1B262E] pb-3.5">
        <div className="flex items-center gap-2.5 min-w-0">
          <MessageSquare size={16} className="text-teal-400 shrink-0" />
          <div className="min-w-0">
            <div className="flex items-center gap-2 flex-wrap">
              <h4 className="text-sm font-bold text-slate-100">
                Project Feedback & Discussion
              </h4>
              <span
                data-testid="milestone-status-badge"
                className={`text-[10px] font-mono font-semibold px-2 py-0.5 rounded border uppercase ${statusMeta.badgeClass}`}
              >
                {statusMeta.label}
              </span>
            </div>
            <p className="text-[11px] text-slate-400 mt-0.5">
              Chronological updates, staff replies, and milestone status history ({total})
            </p>
          </div>
        </div>

        {/* Status Selector */}
        <div className="flex items-center gap-1.5 flex-wrap" role="group" aria-label="Milestone status">
          {Object.entries(MILESTONE_STATUS_META).map(([key, meta]) => {
            const active = milestoneStatus === key;
            return (
              <button
                key={key}
                type="button"
                disabled={updatingStatus || active}
                onClick={() => handleStatusChange(key)}
                className={`px-2.5 py-1 rounded text-[11px] font-medium border transition-colors ${
                  active
                    ? meta.badgeClass
                    : 'bg-[#0B0F12] text-slate-400 border-[#1B262E] hover:text-slate-200 hover:border-slate-600'
                } disabled:cursor-default`}
              >
                {meta.label}
              </button>
            );
          })}
        </div>
      </div>

      {formError && (
        <div
          role="alert"
          className="p-2.5 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs flex items-center justify-between gap-2"
        >
          <span className="inline-flex items-center gap-1.5">
            <AlertCircle size={14} className="shrink-0" />
            <span>{formError}</span>
          </span>
          <button
            type="button"
            onClick={() => setFormError(null)}
            className="text-rose-400 hover:text-rose-200 font-bold"
            aria-label="Dismiss error"
          >
            ×
          </button>
        </div>
      )}

      {/* Thread History */}
      {loading ? (
        <div className="py-8 flex items-center justify-center gap-2 text-xs text-slate-400 font-mono">
          <div className="w-4 h-4 rounded-full border-2 border-teal-500/20 border-t-teal-400 animate-spin" />
          <span>Loading project thread...</span>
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
            onClick={loadInitialThread}
            className="px-2.5 py-1 rounded bg-rose-500/20 hover:bg-rose-500/30 text-rose-200 font-medium inline-flex items-center gap-1"
          >
            <RefreshCw size={12} />
            <span>Retry</span>
          </button>
        </div>
      ) : (
        <div className="space-y-3">
          {hasMore && (
            <div className="text-center">
              <button
                type="button"
                onClick={handleLoadEarlier}
                disabled={loadingEarlier}
                className="px-3 py-1.5 rounded-md bg-[#0B0F12] hover:bg-[#162026] border border-[#1B262E] text-xs text-teal-400 font-medium inline-flex items-center gap-1.5 disabled:opacity-50"
              >
                <History size={13} />
                <span>{loadingEarlier ? 'Loading earlier...' : 'Load earlier messages'}</span>
              </button>
            </div>
          )}

          {items.length === 0 ? (
            <div className="py-8 text-center text-xs text-slate-400 border border-dashed border-[#1B262E] rounded-lg">
              No updates or mentor feedback yet. Post an update below to start the conversation.
            </div>
          ) : (
            <div className="space-y-3">
              {items.map((entry) => {
                const roleBadge = formatRoleBadge(entry.author_role);

                if (entry.entry_type === 'STATUS_CHANGE') {
                  const toMeta = getMilestoneStatusMeta(entry.status_to);
                  return (
                    <div
                      key={entry.id}
                      data-testid={`thread-status-event-${entry.id}`}
                      className="px-3.5 py-2 rounded-lg bg-[#0B0F12] border border-[#1B262E] flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs"
                    >
                      <div className="flex items-center gap-2 flex-wrap">
                        <CheckCircle2 size={13} className="text-teal-400 shrink-0" />
                        <span className="font-semibold text-slate-200">{entry.author_name}</span>
                        <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${roleBadge.classes}`}>
                          {roleBadge.label}
                        </span>
                        <span className="text-slate-300">{entry.content}</span>
                        {entry.status_to && (
                          <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${toMeta.badgeClass}`}>
                            {toMeta.label}
                          </span>
                        )}
                      </div>
                      <span className="text-[10px] font-mono text-slate-500 shrink-0 inline-flex items-center gap-1">
                        <Clock size={10} />
                        {formatTimestamp(entry.created_at)}
                      </span>
                    </div>
                  );
                }

                return (
                  <article
                    key={entry.id}
                    data-testid={`thread-entry-${entry.id}`}
                    className="p-4 rounded-lg bg-[#0B0F12] border border-[#1B262E] space-y-3"
                  >
                    <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-1 text-xs">
                      <div className="flex items-center gap-2 flex-wrap">
                        <span className="font-semibold text-slate-100">{entry.author_name}</span>
                        <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${roleBadge.classes}`}>
                          {roleBadge.label}
                        </span>
                      </div>
                      <span className="text-[10px] font-mono text-slate-500">
                        {formatTimestamp(entry.created_at)}
                      </span>
                    </div>

                    <p className="text-xs text-slate-200 leading-relaxed whitespace-pre-wrap break-words">
                      {entry.content}
                    </p>

                    {entry.link && (
                      <a
                        href={entry.link}
                        target="_blank"
                        rel="noopener noreferrer"
                        className="inline-flex items-center gap-1 text-[11px] font-mono text-teal-400 hover:underline break-all"
                      >
                        <ExternalLink size={11} />
                        <span>{entry.link}</span>
                      </a>
                    )}

                    {/* Nested Chronological Replies */}
                    {entry.comments && entry.comments.length > 0 && (
                      <div className="pl-3 sm:pl-4 border-l-2 border-[#1B262E] space-y-2 pt-1">
                        {entry.comments.map((comment) => {
                          const cRole = formatRoleBadge(comment.author_role);
                          return (
                            <div
                              key={comment.id}
                              data-testid={`thread-comment-${comment.id}`}
                              className="p-2.5 rounded bg-[#11181C] border border-[#1B262E] space-y-1 text-xs"
                            >
                              <div className="flex items-center justify-between gap-2 flex-wrap">
                                <div className="flex items-center gap-1.5">
                                  <span className="font-semibold text-slate-200">
                                    {comment.author_name}
                                  </span>
                                  <span className={`text-[10px] font-mono px-1.5 py-0.5 rounded border ${cRole.classes}`}>
                                    {cRole.label}
                                  </span>
                                </div>
                                <span className="text-[10px] font-mono text-slate-500">
                                  {formatTimestamp(comment.created_at)}
                                </span>
                              </div>
                              <p className="text-slate-300 whitespace-pre-wrap break-words">
                                {comment.content}
                              </p>
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* Inline Reply Form */}
                    <form
                      onSubmit={(e) => handlePostReply(e, entry.id)}
                      className="flex flex-col sm:flex-row gap-2 pt-1"
                    >
                      <input
                        type="text"
                        value={replyDrafts[entry.id] || ''}
                        onChange={(e) =>
                          setReplyDrafts((prev) => ({ ...prev, [entry.id]: e.target.value }))
                        }
                        maxLength={MAX_MSG_LEN}
                        placeholder="Write a reply..."
                        aria-label={`Reply to ${entry.author_name}`}
                        className="flex-1 px-3 py-1.5 rounded bg-[#11181C] border border-[#1B262E] focus:border-teal-500/60 focus:outline-none text-xs text-slate-100 placeholder:text-slate-500"
                      />
                      <button
                        type="submit"
                        disabled={replyingId === entry.id || !(replyDrafts[entry.id] || '').trim()}
                        className="px-3 py-1.5 rounded bg-[#162026] hover:bg-[#1E2B33] disabled:opacity-40 text-teal-300 border border-[#1B262E] text-xs font-medium inline-flex items-center justify-center gap-1.5 shrink-0"
                      >
                        <Send size={12} />
                        <span>{replyingId === entry.id ? 'Sending...' : 'Reply'}</span>
                      </button>
                    </form>
                  </article>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* New Update / Discussion Composer */}
      <form onSubmit={handlePostMessage} className="pt-3 border-t border-[#1B262E] space-y-2.5">
        <label htmlFor={`thread-msg-${projectId}`} className="block text-[11px] font-semibold text-slate-300">
          Post Project Update or Feedback
        </label>
        <textarea
          id={`thread-msg-${projectId}`}
          rows={2}
          maxLength={MAX_MSG_LEN}
          value={newMessage}
          onChange={(e) => setNewMessage(e.target.value)}
          placeholder="Share progress, blockers, or mentor guidance..."
          className="w-full px-3 py-2 rounded-lg bg-[#0B0F12] border border-[#1B262E] focus:border-teal-500/60 focus:outline-none text-xs text-slate-100 placeholder:text-slate-500 resize-y"
        />
        <div className="flex flex-col sm:flex-row gap-2 sm:items-center justify-between">
          <input
            type="url"
            value={newLink}
            onChange={(e) => setNewLink(e.target.value)}
            maxLength={500}
            placeholder="Optional reference link (https://...)"
            aria-label="Optional reference link"
            className="flex-1 px-3 py-1.5 rounded-lg bg-[#0B0F12] border border-[#1B262E] focus:border-teal-500/60 focus:outline-none text-xs text-slate-100 placeholder:text-slate-500"
          />
          <div className="flex items-center justify-between sm:justify-end gap-3">
            <span className="text-[10px] font-mono text-slate-500">
              {newMessage.trim().length}/{MAX_MSG_LEN}
            </span>
            <button
              type="submit"
              disabled={posting || !newMessage.trim()}
              className="px-4 py-1.5 rounded-lg bg-teal-500 hover:bg-teal-400 disabled:opacity-40 text-slate-950 font-semibold text-xs inline-flex items-center gap-1.5 transition-colors"
            >
              <Send size={13} />
              <span>{posting ? 'Posting...' : 'Post Message'}</span>
            </button>
          </div>
        </div>
      </form>
    </section>
  );
};
