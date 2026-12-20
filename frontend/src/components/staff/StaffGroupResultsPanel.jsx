import React, { useState } from 'react';
import {
  ChevronDown,
  ChevronRight,
  Edit3,
  Send,
  RotateCcw,
  CheckCircle2,
  Rocket,
  History,
  AlertCircle,
} from 'lucide-react';
import { resultApi } from '../../api/resultApi';
import { StaffResultCorrectionModal } from '../../pages/Staff/StaffResultCorrectionModal';

const STATUS_BADGE_MAP = {
  DRAFT: 'bg-subtle text-ink-secondary border-hairline',
  UNDER_REVIEW: 'bg-amber-500/15 text-amber-800 dark:text-amber-300 border-amber-500/30',
  APPROVED: 'bg-sky-500/15 text-sky-800 dark:text-sky-300 border-sky-500/30',
  PUBLISHED: 'bg-accent-subtle text-accent border-accent-border',
  CORRECTED: 'bg-emerald-500/15 text-emerald-800 dark:text-emerald-300 border-emerald-500/30',
  MISSING: 'bg-rose-500/10 text-rose-700 dark:text-rose-300 border-rose-500/30',
};

const STATUS_LABEL_MAP = {
  DRAFT: 'Draft',
  UNDER_REVIEW: 'Under Review',
  APPROVED: 'Approved',
  PUBLISHED: 'Published',
  CORRECTED: 'Corrected',
  MISSING: 'Missing',
};

export const StaffGroupResultsPanel = ({
  workspaceId,
  roundId,
  roundData,
  loading,
  onOpenMarksEntry,
  onOpenPublishModal,
  onRefresh,
}) => {
  const [collapsedGroups, setCollapsedGroups] = useState({});
  const [actionLoading, setActionLoading] = useState(false);
  const [actionError, setActionError] = useState(null);
  const [actionSuccess, setActionSuccess] = useState(null);

  // Return for revision modal
  const [showRevisionModal, setShowRevisionModal] = useState(false);
  const [revisionNotes, setRevisionNotes] = useState('');

  // Correction modal
  const [correctingEntry, setCorrectingEntry] = useState(null);

  // History inspection modal
  const [inspectingStudent, setInspectingStudent] = useState(null);

  const toggleGroup = (groupId) => {
    setCollapsedGroups((prev) => ({ ...prev, [groupId]: !prev[groupId] }));
  };

  if (loading) {
    return (
      <div className="p-12 text-center text-xs text-ink-secondary bg-surface border border-hairline rounded-xl">
        Loading group-wise results...
      </div>
    );
  }

  if (!roundData) {
    return (
      <div className="p-8 text-center text-xs text-ink-secondary bg-surface border border-hairline rounded-xl">
        Select a workspace and evaluation round to inspect group-wise results.
      </div>
    );
  }

  const status = roundData.result_status || 'DRAFT';
  const groups = roundData.groups || [];

  const handleLifecycleAction = async (fn, successFallback) => {
    setActionLoading(true);
    setActionError(null);
    setActionSuccess(null);
    try {
      const res = await fn();
      setActionSuccess(res?.message || successFallback);
      if (onRefresh) await onRefresh();
    } catch (err) {
      setActionError(err.message || 'Action failed.');
    } finally {
      setActionLoading(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* Header & Lifecycle Action Bar */}
      <div className="bg-surface border border-hairline rounded-xl p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <span className="text-xs font-mono font-semibold text-accent">{roundData.workspace_id}</span>
            <span className="text-ink-muted">—</span>
            <h3 className="text-base font-semibold text-ink">{roundData.workspace_name}</h3>
            <span className="text-xs text-ink-muted">·</span>
            <span className="text-sm font-medium text-ink-secondary">{roundData.round_title}</span>
            <span
              className={`text-[11px] font-mono font-semibold px-2.5 py-0.5 rounded border ${
                STATUS_BADGE_MAP[status] || STATUS_BADGE_MAP.DRAFT
              }`}
            >
              {STATUS_LABEL_MAP[status] || status}
            </span>
          </div>
          <p className="text-xs text-ink-secondary mt-1">
            {groups.length} group(s) ordered by Group ID · Students sorted by Roll Number · Max Marks: {roundData.max_score}
          </p>
          {roundData.review_notes && (
            <p className="text-xs text-amber-800 dark:text-amber-300 mt-1">
              Review Note: {roundData.review_notes}
            </p>
          )}
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!['PUBLISHED', 'CORRECTED'].includes(status) && (
            <button
              type="button"
              onClick={onOpenMarksEntry}
              className="px-3 py-1.5 text-xs font-medium rounded-lg bg-subtle hover:bg-surface text-ink border border-hairline inline-flex items-center gap-1.5"
            >
              <Edit3 size={13} />
              <span>Enter / Edit Marks</span>
            </button>
          )}

          {status === 'DRAFT' && (
            <button
              type="button"
              disabled={actionLoading}
              onClick={() =>
                handleLifecycleAction(
                  () => resultApi.submitRoundForReview(workspaceId, roundId),
                  'Submitted for review.'
                )
              }
              className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950 inline-flex items-center gap-1.5 disabled:opacity-50"
            >
              <Send size={13} />
              <span>Submit for Review</span>
            </button>
          )}

          {status === 'UNDER_REVIEW' && (
            <>
              <button
                type="button"
                disabled={actionLoading}
                onClick={() => {
                  setRevisionNotes('');
                  setShowRevisionModal(true);
                }}
                className="px-3 py-1.5 text-xs font-medium rounded-lg bg-subtle hover:bg-surface text-ink border border-hairline inline-flex items-center gap-1.5"
              >
                <RotateCcw size={13} />
                <span>Return for Revision</span>
              </button>
              <button
                type="button"
                disabled={actionLoading}
                onClick={() =>
                  handleLifecycleAction(
                    () => resultApi.approveRoundResults(workspaceId, roundId),
                    'Results approved.'
                  )
                }
                className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950 inline-flex items-center gap-1.5 disabled:opacity-50"
              >
                <CheckCircle2 size={13} />
                <span>Approve Results</span>
              </button>
            </>
          )}

          {status === 'APPROVED' && (
            <>
              <button
                type="button"
                disabled={actionLoading}
                onClick={() => {
                  setRevisionNotes('');
                  setShowRevisionModal(true);
                }}
                className="px-3 py-1.5 text-xs font-medium rounded-lg bg-subtle hover:bg-surface text-ink border border-hairline inline-flex items-center gap-1.5"
              >
                <RotateCcw size={13} />
                <span>Return for Revision</span>
              </button>
              <button
                type="button"
                onClick={() => onOpenPublishModal && onOpenPublishModal(roundId)}
                className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950 inline-flex items-center gap-1.5"
              >
                <Rocket size={13} />
                <span>Publish Results</span>
              </button>
            </>
          )}
        </div>
      </div>

      {actionError && (
        <div role="alert" className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-700 dark:text-rose-300 text-xs flex items-center gap-2">
          <AlertCircle size={15} />
          <span>{actionError}</span>
        </div>
      )}

      {actionSuccess && (
        <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-800 dark:text-emerald-300 text-xs flex items-center gap-2">
          <CheckCircle2 size={15} />
          <span>{actionSuccess}</span>
        </div>
      )}

      {/* Expandable / Collapsible Group Sections */}
      {groups.length === 0 ? (
        <div className="p-8 text-center text-xs text-ink-secondary bg-surface border border-hairline rounded-xl">
          No enrolled groups found in this workspace.
        </div>
      ) : (
        groups.map((group) => {
          const isCollapsed = !!collapsedGroups[group.group_id];
          return (
            <div key={group.group_id} className="bg-surface border border-hairline rounded-xl overflow-hidden">
              <button
                type="button"
                onClick={() => toggleGroup(group.group_id)}
                className="w-full px-4 py-3 bg-subtle hover:bg-subtle/80 border-b border-hairline flex flex-wrap items-center justify-between gap-2 text-left"
              >
                <div className="flex items-center gap-2.5">
                  {isCollapsed ? (
                    <ChevronRight size={15} className="text-ink-secondary" />
                  ) : (
                    <ChevronDown size={15} className="text-ink-secondary" />
                  )}
                  <span className="text-xs font-mono font-semibold text-accent">
                    GROUP {String(group.group_id).padStart(2, '0')}
                  </span>
                  <span className="text-sm font-semibold text-ink">{group.group_name}</span>
                  <span className="text-xs text-ink-muted">· {group.project_title}</span>
                </div>
                <span className="text-[11px] font-mono text-ink-secondary">
                  {group.member_count} {group.member_count === 1 ? 'member' : 'members'}
                </span>
              </button>

              {!isCollapsed && (
                <div className="overflow-x-auto">
                  <table className="w-full text-left text-xs">
                    <thead className="bg-sidebar border-b border-hairline text-ink-secondary font-mono text-[10px] uppercase">
                      <tr>
                        <th className="py-2.5 px-4">Roll Number</th>
                        <th className="py-2.5 px-4">Student Name</th>
                        <th className="py-2.5 px-4 text-right">Marks</th>
                        <th className="py-2.5 px-4">Status</th>
                        <th className="py-2.5 px-4 text-right">Actions</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-hairline">
                      {(group.students || []).map((st) => (
                        <tr key={st.student_id} className="hover:bg-subtle/40">
                          <td className="py-2.5 px-4 font-mono text-ink font-medium">{st.roll_number}</td>
                          <td className="py-2.5 px-4 text-ink font-medium">{st.student_name}</td>
                          <td className="py-2.5 px-4 text-right font-mono font-semibold text-ink">
                            {st.score !== null && st.score !== undefined
                              ? `${st.score}/${st.max_score}`
                              : '—'}
                          </td>
                          <td className="py-2.5 px-4">
                            <span
                              className={`inline-flex items-center px-2 py-0.5 rounded text-[10px] font-mono font-semibold border ${
                                STATUS_BADGE_MAP[st.status] || STATUS_BADGE_MAP.DRAFT
                              }`}
                            >
                              {STATUS_LABEL_MAP[st.status] || st.status}
                            </span>
                          </td>
                          <td className="py-2.5 px-4 text-right space-x-2">
                            {st.result_entry_id && (
                              <button
                                type="button"
                                onClick={() => setInspectingStudent({ ...st, group })}
                                className="px-2 py-1 text-[11px] font-medium rounded bg-subtle hover:bg-surface text-ink-secondary hover:text-ink border border-hairline inline-flex items-center gap-1"
                              >
                                <History size={11} />
                                <span>Details</span>
                              </button>
                            )}
                            {st.result_entry_id && ['PUBLISHED', 'CORRECTED'].includes(status) && (
                              <button
                                type="button"
                                onClick={() =>
                                  setCorrectingEntry({
                                    entryId: st.result_entry_id,
                                    studentName: st.student_name,
                                    roundTitle: roundData.round_title,
                                    currentScore: st.score,
                                    maxScore: st.max_score,
                                  })
                                }
                                className="px-2 py-1 text-[11px] font-medium rounded bg-accent-subtle text-accent border border-accent-border hover:opacity-90"
                              >
                                Correct
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          );
        })
      )}

      {/* Return for Revision Modal */}
      {showRevisionModal && (
        <div className="fixed inset-0 z-50 bg-slate-950/75 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-surface border border-hairline rounded-xl w-full max-w-md p-5 space-y-4">
            <h4 className="text-sm font-semibold text-ink">Return Evaluation for Revision</h4>
            <p className="text-xs text-ink-secondary">
              Provide revision instructions for returning <strong>{roundData.round_title}</strong> back to Draft.
            </p>
            <textarea
              rows={3}
              value={revisionNotes}
              onChange={(e) => setRevisionNotes(e.target.value)}
              placeholder="Reason or requested corrections..."
              className="w-full px-3 py-2 text-xs bg-canvas border border-hairline rounded-lg text-ink outline-none focus:border-accent"
            />
            <div className="flex justify-end gap-2">
              <button
                type="button"
                onClick={() => setShowRevisionModal(false)}
                className="px-3 py-1.5 text-xs text-ink-secondary hover:text-ink"
              >
                Cancel
              </button>
              <button
                type="button"
                disabled={actionLoading}
                onClick={async () => {
                  await handleLifecycleAction(
                    () => resultApi.returnRoundForRevision(workspaceId, roundId, revisionNotes),
                    'Returned for revision.'
                  );
                  setShowRevisionModal(false);
                }}
                className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950"
              >
                Return to Draft
              </button>
            </div>
          </div>
        </div>
      )}

      {/* Student Detail & Revision History Modal */}
      {inspectingStudent && (
        <div className="fixed inset-0 z-50 bg-slate-950/75 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-surface border border-hairline rounded-xl w-full max-w-lg p-5 space-y-4 max-h-[85vh] overflow-y-auto">
            <div className="flex items-start justify-between border-b border-hairline pb-3">
              <div>
                <div className="text-[11px] font-mono text-accent">
                  {inspectingStudent.roll_number} · {inspectingStudent.group?.group_name}
                </div>
                <h4 className="text-base font-semibold text-ink">{inspectingStudent.student_name}</h4>
              </div>
              <button
                type="button"
                onClick={() => setInspectingStudent(null)}
                className="text-xs text-ink-secondary hover:text-ink"
              >
                Close
              </button>
            </div>

            <div className="flex items-center justify-between p-3 rounded-lg bg-subtle border border-hairline">
              <span className="text-xs text-ink-secondary">Final Score</span>
              <span className="text-base font-mono font-bold text-ink">
                {inspectingStudent.score}/{inspectingStudent.max_score}
              </span>
            </div>

            {inspectingStudent.component_scores?.length > 0 && (
              <div className="space-y-2">
                <div className="text-xs font-semibold text-ink">Component Breakdown</div>
                <div className="divide-y divide-hairline border border-hairline rounded-lg overflow-hidden">
                  {inspectingStudent.component_scores.map((cs) => (
                    <div key={cs.component_id} className="px-3 py-2 flex items-center justify-between text-xs bg-canvas">
                      <div>
                        <span className="font-medium text-ink">{cs.component_name}</span>
                        <span className="ml-2 text-[10px] font-mono px-1.5 py-0.5 rounded bg-subtle text-ink-muted">
                          {cs.assessment_type === 'GROUP_SHARED' ? 'Group-Shared' : 'Individual'}
                        </span>
                      </div>
                      <span className="font-mono font-semibold text-ink">
                        {cs.score !== null && cs.score !== undefined ? `${cs.score}/${cs.max_score}` : '—'}
                      </span>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {inspectingStudent.feedback && (
              <div className="space-y-1">
                <div className="text-xs font-semibold text-ink">Faculty Feedback</div>
                <p className="text-xs text-ink-secondary p-3 rounded-lg bg-subtle border border-hairline">
                  {inspectingStudent.feedback}
                </p>
              </div>
            )}

            {inspectingStudent.history?.length > 0 && (
              <div className="space-y-2">
                <div className="text-xs font-semibold text-ink">Revision & Publication History</div>
                <div className="space-y-1.5">
                  {inspectingStudent.history.map((h, idx) => (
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
                          : `Score: ${h.new_score}`}
                        {h.actor_name ? ` · by ${h.actor_name}` : ''}
                      </div>
                      {h.reason && <div className="text-ink-muted mt-0.5">{h.reason}</div>}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        </div>
      )}

      {/* Score Correction Modal */}
      {correctingEntry && (
        <StaffResultCorrectionModal
          entryId={correctingEntry.entryId}
          studentName={correctingEntry.studentName}
          roundTitle={correctingEntry.roundTitle}
          currentScore={correctingEntry.currentScore}
          maxScore={correctingEntry.maxScore}
          onClose={() => setCorrectingEntry(null)}
          onSuccess={() => {
            setCorrectingEntry(null);
            if (onRefresh) onRefresh();
          }}
        />
      )}
    </div>
  );
};
