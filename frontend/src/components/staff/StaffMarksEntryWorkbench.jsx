import React, { useState, useEffect, useRef } from 'react';
import {
  Save,
  Upload,
  Download,
  Plus,
  Trash2,
  CheckCircle2,
  AlertCircle,
  Send,
  Settings2,
} from 'lucide-react';
import { resultApi } from '../../api/resultApi';

export const StaffMarksEntryWorkbench = ({
  workspaceId,
  roundId,
  roundData,
  onRefresh,
  onBackToGroups,
}) => {
  const [components, setComponents] = useState([]);
  const [showComponentEditor, setShowComponentEditor] = useState(false);
  const [savingComponents, setSavingComponents] = useState(false);

  // Map student_id -> { score, feedback, component_scores: { [compId]: value } }
  const [draftMarks, setDraftMarks] = useState({});
  const [savingMarks, setSavingMarks] = useState(false);
  const [autosaveStatus, setAutosaveStatus] = useState('');
  const [errorMsg, setErrorMsg] = useState(null);
  const [successMsg, setSuccessMsg] = useState(null);
  const [submittingReview, setSubmittingReview] = useState(false);

  const fileInputRef = useRef(null);
  const autosaveTimerRef = useRef(null);

  useEffect(() => {
    if (!roundData) return;
    const comps = roundData.components || [];
    setComponents(
      comps.map((c) => ({
        id: c.id,
        name: c.name,
        max_score: Number(c.max_score),
        assessment_type: c.assessment_type || 'INDIVIDUAL',
        order_index: c.order_index || 1,
      }))
    );

    const initial = {};
    (roundData.groups || []).forEach((g) => {
      (g.students || []).forEach((st) => {
        const compMap = {};
        (st.component_scores || []).forEach((cs) => {
          compMap[cs.component_id] = cs.score !== null && cs.score !== undefined ? String(cs.score) : '';
        });
        initial[st.student_id] = {
          score: st.score !== null && st.score !== undefined ? String(st.score) : '',
          feedback: st.feedback || '',
          component_scores: compMap,
        };
      });
    });
    setDraftMarks(initial);
    setErrorMsg(null);
  }, [roundData]);

  useEffect(() => {
    return () => {
      if (autosaveTimerRef.current) clearTimeout(autosaveTimerRef.current);
    };
  }, []);

  if (!roundData) {
    return (
      <div className="p-8 text-center text-xs text-ink-secondary bg-surface border border-hairline rounded-xl">
        Select an evaluation round to enter marks.
      </div>
    );
  }

  const isLocked = ['PUBLISHED', 'CORRECTED'].includes(roundData.result_status);
  const hasComponents = components.length > 0 && components.every((c) => c.id);

  // Validation helpers
  const validateStudent = (stId) => {
    const entry = draftMarks[stId];
    if (!entry) return { valid: false, missing: true, error: 'Missing marks', total: null };

    if (hasComponents) {
      let sum = 0;
      let anyMissing = false;
      for (const comp of components) {
        const raw = entry.component_scores?.[comp.id];
        if (raw === undefined || raw === null || String(raw).trim() === '') {
          anyMissing = true;
          continue;
        }
        const num = Number(raw);
        if (Number.isNaN(num) || num < 0 || num > Number(comp.max_score)) {
          return {
            valid: false,
            missing: false,
            error: `${comp.name} must be 0-${comp.max_score}`,
            total: null,
          };
        }
        sum += num;
      }
      if (anyMissing) {
        return { valid: false, missing: true, error: 'Missing component mark(s)', total: Math.round(sum * 100) / 100 };
      }
      return { valid: true, missing: false, error: null, total: Math.round(sum * 100) / 100 };
    }

    const raw = entry.score;
    if (raw === undefined || raw === null || String(raw).trim() === '') {
      return { valid: false, missing: true, error: 'Missing score', total: null };
    }
    const num = Number(raw);
    if (Number.isNaN(num) || num < 0 || num > Number(roundData.max_score)) {
      return {
        valid: false,
        missing: false,
        error: `Score must be 0-${roundData.max_score}`,
        total: null,
      };
    }
    return { valid: true, missing: false, error: null, total: Math.round(num * 100) / 100 };
  };

  let missingOrInvalidCount = 0;
  let hasInvalidRange = false;
  (roundData.groups || []).forEach((g) => {
    (g.students || []).forEach((st) => {
      const v = validateStudent(st.student_id);
      if (!v.valid) missingOrInvalidCount += 1;
      if (!v.valid && !v.missing) hasInvalidRange = true;
    });
  });

  const scheduleAutosave = (nextMarks) => {
    if (isLocked) return;
    if (autosaveTimerRef.current) clearTimeout(autosaveTimerRef.current);
    setAutosaveStatus('Unsaved changes...');
    autosaveTimerRef.current = setTimeout(() => {
      persistMarks(nextMarks, true);
    }, 1400);
  };

  const handleTotalScoreChange = (studentId, val) => {
    const next = {
      ...draftMarks,
      [studentId]: {
        ...(draftMarks[studentId] || { component_scores: {}, feedback: '' }),
        score: val,
      },
    };
    setDraftMarks(next);
    scheduleAutosave(next);
  };

  const handleComponentScoreChange = (group, studentId, comp, val) => {
    const next = { ...draftMarks };
    if (comp.assessment_type === 'GROUP_SHARED') {
      // Sync group-shared component across all members of this group
      (group.students || []).forEach((member) => {
        const prev = next[member.student_id] || { score: '', feedback: '', component_scores: {} };
        next[member.student_id] = {
          ...prev,
          component_scores: {
            ...(prev.component_scores || {}),
            [comp.id]: val,
          },
        };
      });
    } else {
      const prev = next[studentId] || { score: '', feedback: '', component_scores: {} };
      next[studentId] = {
        ...prev,
        component_scores: {
          ...(prev.component_scores || {}),
          [comp.id]: val,
        },
      };
    }
    setDraftMarks(next);
    scheduleAutosave(next);
  };

  const handleFeedbackChange = (studentId, val) => {
    const next = {
      ...draftMarks,
      [studentId]: {
        ...(draftMarks[studentId] || { score: '', component_scores: {} }),
        feedback: val,
      },
    };
    setDraftMarks(next);
    scheduleAutosave(next);
  };

  const persistMarks = async (marksSnapshot = draftMarks, isAuto = false) => {
    if (isLocked) return;
    if (hasInvalidRange) {
      if (!isAuto) setErrorMsg('Fix out-of-range marks before saving.');
      return;
    }

    const entries = [];
    (roundData.groups || []).forEach((g) => {
      (g.students || []).forEach((st) => {
        const item = marksSnapshot[st.student_id];
        if (!item) return;
        if (hasComponents) {
          const compPayload = {};
          let hasAny = false;
          components.forEach((c) => {
            const raw = item.component_scores?.[c.id];
            if (raw !== undefined && raw !== null && String(raw).trim() !== '') {
              const num = Number(raw);
              if (!Number.isNaN(num) && num >= 0 && num <= Number(c.max_score)) {
                compPayload[c.id] = num;
                hasAny = true;
              }
            }
          });
          if (hasAny || item.feedback) {
            entries.push({
              student_id: st.student_id,
              feedback: item.feedback || null,
              component_scores: compPayload,
            });
          }
        } else {
          const raw = item.score;
          const hasNum = raw !== undefined && raw !== null && String(raw).trim() !== '';
          if (hasNum || item.feedback) {
            const num = hasNum ? Number(raw) : null;
            if (hasNum && (Number.isNaN(num) || num < 0 || num > Number(roundData.max_score))) {
              return;
            }
            entries.push({
              student_id: st.student_id,
              score: num,
              feedback: item.feedback || null,
            });
          }
        }
      });
    });

    if (entries.length === 0) {
      setAutosaveStatus('');
      return;
    }

    setSavingMarks(true);
    if (!isAuto) {
      setErrorMsg(null);
      setSuccessMsg(null);
    }
    try {
      const res = await resultApi.saveRoundMarks(workspaceId, roundId, entries);
      setAutosaveStatus(isAuto ? 'Autosaved' : 'Saved');
      if (!isAuto) {
        setSuccessMsg(res.message || 'Marks saved.');
        if (onRefresh) await onRefresh();
      }
    } catch (err) {
      setErrorMsg(err.message || 'Failed to save marks.');
      setAutosaveStatus('Save failed');
    } finally {
      setSavingMarks(false);
    }
  };

  const handleSaveComponents = async () => {
    setSavingComponents(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      await resultApi.configureRoundComponents(workspaceId, roundId, components);
      setShowComponentEditor(false);
      setSuccessMsg('Assessment components updated.');
      if (onRefresh) await onRefresh();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to update components.');
    } finally {
      setSavingComponents(false);
    }
  };

  const handleCsvUpload = async (e) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      const res = await resultApi.importRoundMarksCsv(workspaceId, roundId, file);
      setSuccessMsg(res.message || 'CSV marks imported successfully.');
      if (onRefresh) await onRefresh();
    } catch (err) {
      setErrorMsg(err.message || 'CSV import failed.');
    } finally {
      e.target.value = '';
    }
  };

  const handleSubmitForReview = async () => {
    if (missingOrInvalidCount > 0) {
      setErrorMsg(`Cannot submit for review: ${missingOrInvalidCount} student(s) have missing or invalid marks.`);
      return;
    }
    setSubmittingReview(true);
    setErrorMsg(null);
    setSuccessMsg(null);
    try {
      await persistMarks(draftMarks, false);
      const res = await resultApi.submitRoundForReview(workspaceId, roundId);
      setSuccessMsg(res.message || 'Submitted for review.');
      if (onRefresh) await onRefresh();
      if (onBackToGroups) onBackToGroups();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to submit for review.');
    } finally {
      setSubmittingReview(false);
    }
  };

  return (
    <div className="space-y-4">
      {/* Toolbar */}
      <div className="bg-surface border border-hairline rounded-xl p-4 flex flex-col lg:flex-row lg:items-center justify-between gap-3">
        <div>
          <div className="flex items-center gap-2">
            <h3 className="text-sm font-semibold text-ink">
              Marks Entry — {roundData.round_title}
            </h3>
            <span className="text-[11px] font-mono px-2 py-0.5 rounded bg-accent-subtle text-accent border border-accent-border">
              Max: {roundData.max_score}
            </span>
            {autosaveStatus && (
              <span className="text-[11px] font-mono text-ink-muted">{autosaveStatus}</span>
            )}
          </div>
          <p className="text-xs text-ink-secondary mt-0.5">
            {hasComponents
              ? `${components.length} assessment component(s) configured. Group-Shared marks sync automatically across group members.`
              : 'Direct round marks entry. Configure components to separate Individual vs Group-Shared marks.'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          {!isLocked && (
            <>
              <button
                type="button"
                onClick={() => setShowComponentEditor(!showComponentEditor)}
                className="px-3 py-1.5 text-xs font-medium rounded-lg bg-subtle hover:bg-surface text-ink border border-hairline inline-flex items-center gap-1.5"
              >
                <Settings2 size={13} />
                <span>Configure Components</span>
              </button>

              <input
                ref={fileInputRef}
                type="file"
                accept=".csv,text/csv"
                onChange={handleCsvUpload}
                className="hidden"
              />
              <button
                type="button"
                onClick={() => fileInputRef.current?.click()}
                className="px-3 py-1.5 text-xs font-medium rounded-lg bg-subtle hover:bg-surface text-ink border border-hairline inline-flex items-center gap-1.5"
              >
                <Upload size={13} />
                <span>Import CSV</span>
              </button>
            </>
          )}

          <button
            type="button"
            onClick={() => resultApi.exportWorkspaceResultsCsv(workspaceId)}
            className="px-3 py-1.5 text-xs font-medium rounded-lg bg-subtle hover:bg-surface text-ink border border-hairline inline-flex items-center gap-1.5"
          >
            <Download size={13} />
            <span>Export CSV</span>
          </button>

          {!isLocked && (
            <>
              <button
                type="button"
                onClick={() => persistMarks(draftMarks, false)}
                disabled={savingMarks || hasInvalidRange}
                className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-subtle hover:bg-surface text-ink border border-hairline inline-flex items-center gap-1.5 disabled:opacity-50"
              >
                <Save size={13} />
                <span>{savingMarks ? 'Saving...' : 'Save Draft'}</span>
              </button>

              {roundData.result_status === 'DRAFT' && (
                <button
                  type="button"
                  onClick={handleSubmitForReview}
                  disabled={submittingReview || missingOrInvalidCount > 0}
                  className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950 inline-flex items-center gap-1.5 disabled:opacity-50"
                >
                  <Send size={13} />
                  <span>{submittingReview ? 'Submitting...' : 'Submit for Review'}</span>
                </button>
              )}
            </>
          )}
        </div>
      </div>

      {errorMsg && (
        <div role="alert" className="p-3 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-700 dark:text-rose-300 text-xs flex items-center gap-2">
          <AlertCircle size={15} />
          <span>{errorMsg}</span>
        </div>
      )}

      {successMsg && (
        <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-800 dark:text-emerald-300 text-xs flex items-center gap-2">
          <CheckCircle2 size={15} />
          <span>{successMsg}</span>
        </div>
      )}

      {/* Assessment Components Configurator */}
      {showComponentEditor && !isLocked && (
        <div className="bg-surface border border-hairline rounded-xl p-4 space-y-3">
          <div className="flex items-center justify-between">
            <div>
              <h4 className="text-xs font-semibold text-ink">Assessment Components</h4>
              <p className="text-[11px] text-ink-secondary">
                Distinguish between Individual marks and Group-Shared marks. Total round max score updates automatically.
              </p>
            </div>
            <button
              type="button"
              onClick={() =>
                setComponents([
                  ...components,
                  { name: '', max_score: 10, assessment_type: 'INDIVIDUAL', order_index: components.length + 1 },
                ])
              }
              className="px-2.5 py-1 text-xs font-medium rounded bg-accent-subtle text-accent border border-accent-border inline-flex items-center gap-1"
            >
              <Plus size={12} /> Add Component
            </button>
          </div>

          <div className="space-y-2">
            {components.map((comp, idx) => (
              <div key={idx} className="grid grid-cols-1 sm:grid-cols-12 gap-2 items-center">
                <input
                  type="text"
                  placeholder="Component name (e.g., Code Implementation)"
                  value={comp.name}
                  onChange={(e) => {
                    const copy = [...components];
                    copy[idx].name = e.target.value;
                    setComponents(copy);
                  }}
                  className="sm:col-span-5 px-3 py-1.5 text-xs bg-canvas border border-hairline rounded text-ink"
                />
                <input
                  type="number"
                  min="1"
                  step="0.5"
                  placeholder="Max Marks"
                  value={comp.max_score}
                  onChange={(e) => {
                    const copy = [...components];
                    copy[idx].max_score = Number(e.target.value);
                    setComponents(copy);
                  }}
                  className="sm:col-span-2 px-3 py-1.5 text-xs font-mono bg-canvas border border-hairline rounded text-ink"
                />
                <select
                  value={comp.assessment_type}
                  onChange={(e) => {
                    const copy = [...components];
                    copy[idx].assessment_type = e.target.value;
                    setComponents(copy);
                  }}
                  className="sm:col-span-4 px-3 py-1.5 text-xs bg-canvas border border-hairline rounded text-ink"
                >
                  <option value="INDIVIDUAL">Individual Assessment</option>
                  <option value="GROUP_SHARED">Group-Shared Assessment</option>
                </select>
                <button
                  type="button"
                  onClick={() => setComponents(components.filter((_, i) => i !== idx))}
                  className="sm:col-span-1 p-1.5 text-rose-600 dark:text-rose-400 hover:bg-rose-500/10 rounded justify-self-center"
                  title="Remove component"
                >
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
          </div>

          <div className="flex justify-end gap-2 pt-2 border-t border-hairline">
            <button
              type="button"
              onClick={() => setShowComponentEditor(false)}
              className="px-3 py-1.5 text-xs text-ink-secondary hover:text-ink"
            >
              Cancel
            </button>
            <button
              type="button"
              onClick={handleSaveComponents}
              disabled={savingComponents || components.length === 0}
              className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950 disabled:opacity-50"
            >
              {savingComponents ? 'Saving...' : 'Apply Components'}
            </button>
          </div>
        </div>
      )}

      {/* Missing marks summary */}
      {missingOrInvalidCount > 0 && !isLocked && (
        <div className="px-3.5 py-2 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-800 dark:text-amber-300 text-xs flex items-center justify-between">
          <span>
            {missingOrInvalidCount} student row(s) have missing or invalid marks. Complete all entries before submitting for review.
          </span>
        </div>
      )}

      {/* Group-wise Marks Entry Tables */}
      {(roundData.groups || []).map((group, gIdx) => (
        <div key={group.group_id} className="bg-surface border border-hairline rounded-xl overflow-hidden">
          <div className="px-4 py-2.5 bg-subtle border-b border-hairline flex flex-wrap items-center justify-between gap-2">
            <div className="flex items-center gap-2">
              <span className="text-[11px] font-mono font-semibold px-2 py-0.5 rounded bg-accent-subtle text-accent border border-accent-border">
                GROUP {String(group.group_id).padStart(2, '0')}
              </span>
              <span className="text-xs font-semibold text-ink">{group.group_name}</span>
              <span className="text-xs text-ink-muted">— {group.project_title}</span>
            </div>
            <span className="text-[11px] font-mono text-ink-muted">{group.member_count} members</span>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs">
              <thead className="bg-sidebar border-b border-hairline text-ink-secondary font-mono text-[10px] uppercase">
                <tr>
                  <th className="py-2.5 px-3">Roll Number</th>
                  <th className="py-2.5 px-3">Student Name</th>
                  {hasComponents ? (
                    components.map((c) => (
                      <th key={c.id} className="py-2.5 px-3">
                        <div>{c.name}</div>
                        <div className="text-[9px] text-ink-muted font-normal">
                          Max {c.max_score} · {c.assessment_type === 'GROUP_SHARED' ? 'Group' : 'Indiv'}
                        </div>
                      </th>
                    ))
                  ) : (
                    <th className="py-2.5 px-3">Marks (/{roundData.max_score})</th>
                  )}
                  <th className="py-2.5 px-3">Total</th>
                  <th className="py-2.5 px-3">Faculty Feedback</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-hairline">
                {(group.students || []).map((st) => {
                  const valState = validateStudent(st.student_id);
                  const current = draftMarks[st.student_id] || { score: '', feedback: '', component_scores: {} };
                  return (
                    <tr key={st.student_id} className="hover:bg-subtle/50">
                      <td className="py-2.5 px-3 font-mono text-ink font-medium">{st.roll_number}</td>
                      <td className="py-2.5 px-3 text-ink font-medium">{st.student_name}</td>

                      {hasComponents ? (
                        components.map((c) => {
                          const raw = current.component_scores?.[c.id] ?? '';
                          const num = Number(raw);
                          const bad = raw !== '' && (Number.isNaN(num) || num < 0 || num > Number(c.max_score));
                          return (
                            <td key={c.id} className="py-2 px-3">
                              <input
                                type="number"
                                min="0"
                                max={c.max_score}
                                step="0.5"
                                disabled={isLocked}
                                value={raw}
                                onChange={(e) => handleComponentScoreChange(group, st.student_id, c, e.target.value)}
                                placeholder="—"
                                className={`w-20 px-2 py-1 rounded border text-xs font-mono bg-canvas text-ink outline-none ${
                                  bad
                                    ? 'border-rose-500 ring-1 ring-rose-500/30'
                                    : 'border-hairline focus:border-accent'
                                }`}
                              />
                            </td>
                          );
                        })
                      ) : (
                        <td className="py-2 px-3">
                          <input
                            type="number"
                            min="0"
                            max={roundData.max_score}
                            step="0.5"
                            disabled={isLocked}
                            value={current.score}
                            onChange={(e) => handleTotalScoreChange(st.student_id, e.target.value)}
                            placeholder="—"
                            className={`w-24 px-2.5 py-1 rounded border text-xs font-mono bg-canvas text-ink outline-none ${
                              !valState.valid && !valState.missing
                                ? 'border-rose-500 ring-1 ring-rose-500/30'
                                : 'border-hairline focus:border-accent'
                            }`}
                          />
                        </td>
                      )}

                      <td className="py-2.5 px-3 font-mono">
                        {valState.total !== null ? (
                          <span className={valState.valid ? 'font-semibold text-ink' : 'text-amber-700 dark:text-amber-300'}>
                            {valState.total}/{roundData.max_score}
                          </span>
                        ) : (
                          <span className="text-rose-600 dark:text-rose-400 text-[11px]">Missing</span>
                        )}
                        {valState.error && !valState.missing && (
                          <div className="text-[10px] text-rose-600 dark:text-rose-400">{valState.error}</div>
                        )}
                      </td>

                      <td className="py-2 px-3">
                        <input
                          type="text"
                          disabled={isLocked}
                          value={current.feedback}
                          onChange={(e) => handleFeedbackChange(st.student_id, e.target.value)}
                          placeholder="Student-visible feedback..."
                          className="w-full min-w-[180px] px-2.5 py-1 rounded border border-hairline bg-canvas text-xs text-ink placeholder:text-ink-muted focus:border-accent outline-none"
                        />
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      ))}
    </div>
  );
};
