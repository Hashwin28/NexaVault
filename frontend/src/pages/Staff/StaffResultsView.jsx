import React, { useState, useEffect, useMemo } from 'react';
import { workspaceApi } from '../../api/workspaceApi';
import { resultApi } from '../../api/resultApi';
import { StaffGroupResultsPanel } from '../../components/staff/StaffGroupResultsPanel';
import { StaffMarksEntryWorkbench } from '../../components/staff/StaffMarksEntryWorkbench';

export const StaffResultsView = ({ selectedWorkspaceId }) => {
  const [workspaces, setWorkspaces] = useState([]);
  const [activeWorkspaceId, setActiveWorkspaceId] = useState(selectedWorkspaceId || '');
  const [loadingWorkspaces, setLoadingWorkspaces] = useState(true);

  // Results data state
  const [resultsData, setResultsData] = useState(null);
  const [loadingResults, setLoadingResults] = useState(false);
  const [resultsError, setResultsError] = useState(null);

  // CSV export state
  const [exportingCsv, setExportingCsv] = useState(false);
  const [exportSuccessMsg, setExportSuccessMsg] = useState(null);

  // Publication Modal State
  const [showPublishModal, setShowPublishModal] = useState(false);
  const [selectedRoundToPublish, setSelectedRoundToPublish] = useState('ALL');
  const [publishingResults, setPublishingResults] = useState(false);
  const [publishSuccessMsg, setPublishSuccessMsg] = useState(null);
  const [publishError, setPublishError] = useState(null);
  const [confirmPublishChecked, setConfirmPublishChecked] = useState(false);

  // Filters & Search
  const [searchTerm, setSearchTerm] = useState('');
  const [filterFinalStatus, setFilterFinalStatus] = useState('ALL');
  const [filterCompletion, setFilterCompletion] = useState('ALL');

  // Selected student for detail scorecard modal
  const [inspectStudent, setInspectStudent] = useState(null);

  // Results Module Sub-Views: 'overview' | 'groups' | 'marks' | 'ledger'
  const [activeSubView, setActiveSubView] = useState('overview');
  const [overviewData, setOverviewData] = useState(null);
  const [loadingOverview, setLoadingOverview] = useState(true);
  const [overviewYear, setOverviewYear] = useState('ALL');
  const [overviewStatus, setOverviewStatus] = useState('ALL');
  const [overviewSearch, setOverviewSearch] = useState('');

  // Selected Round for Group-wise Results & Marks Entry
  const [selectedRoundId, setSelectedRoundId] = useState(null);
  const [roundGroupData, setRoundGroupData] = useState(null);
  const [loadingRoundGroup, setLoadingRoundGroup] = useState(false);

  // New Review Round Modal
  const [showNewRoundModal, setShowNewRoundModal] = useState(false);
  const [newRoundWsId, setNewRoundWsId] = useState('');
  const [newRoundTitle, setNewRoundTitle] = useState('');
  const [newRoundMaxScore, setNewRoundMaxScore] = useState(50);
  const [newRoundDueDate, setNewRoundDueDate] = useState('');
  const [creatingRound, setCreatingRound] = useState(false);
  const [newRoundError, setNewRoundError] = useState(null);

  // Fetch workspaces & overview on mount
  useEffect(() => {
    fetchWorkspaces();
  }, []);

  useEffect(() => {
    fetchStaffOverview();
  }, [overviewYear, overviewStatus]);

  useEffect(() => {
    if (activeWorkspaceId && selectedRoundId && (activeSubView === 'groups' || activeSubView === 'marks')) {
      fetchRoundGroupResults(activeWorkspaceId, selectedRoundId);
    }
  }, [activeWorkspaceId, selectedRoundId, activeSubView]);

  const fetchStaffOverview = async () => {
    setLoadingOverview(true);
    try {
      const data = await resultApi.getStaffOverview({
        academicYear: overviewYear,
        status: overviewStatus,
        search: overviewSearch,
      });
      setOverviewData(data);
    } catch (err) {
      console.error('Failed to load staff results overview:', err);
    } finally {
      setLoadingOverview(false);
    }
  };

  const fetchRoundGroupResults = async (wsId, rId) => {
    setLoadingRoundGroup(true);
    try {
      const data = await resultApi.getRoundGroupResults(wsId, rId);
      setRoundGroupData(data);
    } catch (err) {
      console.error('Failed to load round group results:', err);
      setRoundGroupData(null);
    } finally {
      setLoadingRoundGroup(false);
    }
  };

  const handleOpenRoundView = (wsId, rId, targetView = 'groups') => {
    setActiveWorkspaceId(wsId);
    setSelectedRoundId(rId);
    setActiveSubView(targetView);
  };

  const handleCreateRound = async (e) => {
    e.preventDefault();
    const targetWs = newRoundWsId || activeWorkspaceId || workspaces[0]?.id;
    if (!targetWs || !newRoundTitle.trim() || !newRoundDueDate) {
      setNewRoundError('Workspace, round title, and due date are required.');
      return;
    }
    setCreatingRound(true);
    setNewRoundError(null);
    try {
      const created = await workspaceApi.createRound(targetWs, {
        title: newRoundTitle.trim(),
        max_score: Number(newRoundMaxScore) || 50,
        due_date: new Date(newRoundDueDate).toISOString(),
        is_open: true,
      });
      setShowNewRoundModal(false);
      setNewRoundTitle('');
      await fetchStaffOverview();
      if (targetWs === activeWorkspaceId) {
        await fetchWorkspaceResults(targetWs);
      }
      if (created?.id) {
        handleOpenRoundView(targetWs, created.id, 'marks');
      }
    } catch (err) {
      setNewRoundError(err.message || 'Failed to create review round.');
    } finally {
      setCreatingRound(false);
    }
  };

  // Update active workspace if parent prop changes
  useEffect(() => {
    if (selectedWorkspaceId && selectedWorkspaceId !== activeWorkspaceId) {
      setActiveWorkspaceId(selectedWorkspaceId);
    }
  }, [selectedWorkspaceId]);

  // Fetch workspace results whenever activeWorkspaceId changes
  useEffect(() => {
    if (activeWorkspaceId) {
      fetchWorkspaceResults(activeWorkspaceId);
    } else {
      setResultsData(null);
    }
  }, [activeWorkspaceId]);

  const fetchWorkspaces = async () => {
    setLoadingWorkspaces(true);
    try {
      const data = await workspaceApi.getMyWorkspaces();
      const list = data || [];
      setWorkspaces(list);
      if (!activeWorkspaceId && list.length > 0) {
        setActiveWorkspaceId(list[0].id);
      }
    } catch (err) {
      console.error('Failed to load workspaces for results:', err);
    } finally {
      setLoadingWorkspaces(false);
    }
  };

  const fetchWorkspaceResults = async (wsId) => {
    setLoadingResults(true);
    setResultsError(null);
    try {
      const data = await resultApi.getWorkspaceResults(wsId);
      setResultsData(data);
      if (data?.rounds?.length > 0 && (!selectedRoundId || !data.rounds.some((r) => r.id === selectedRoundId))) {
        setSelectedRoundId(data.rounds[0].id);
      }
    } catch (err) {
      setResultsError(err.message || 'Failed to load workspace results ledger.');
      setResultsData(null);
    } finally {
      setLoadingResults(false);
    }
  };

  const handleExportCsv = async () => {
    if (!activeWorkspaceId) return;
    setExportingCsv(true);
    setExportSuccessMsg(null);
    try {
      const filename = await resultApi.exportWorkspaceResultsCsv(activeWorkspaceId);
      setExportSuccessMsg(`Successfully exported: ${filename}`);
      setTimeout(() => setExportSuccessMsg(null), 5000);
    } catch (err) {
      setResultsError(err.message || 'CSV Export failed. Please try again.');
    } finally {
      setExportingCsv(false);
    }
  };

  const handleOpenPublishModal = (roundId = 'ALL') => {
    setSelectedRoundToPublish(roundId);
    setPublishError(null);
    setConfirmPublishChecked(false);
    setShowPublishModal(true);
  };

  const handleExecutePublish = async () => {
    if (!activeWorkspaceId || !confirmPublishChecked) return;
    setPublishingResults(true);
    setPublishError(null);
    try {
      let resp;
      if (selectedRoundToPublish === 'ALL') {
        resp = await resultApi.publishWorkspaceResults(activeWorkspaceId);
      } else {
        resp = await resultApi.publishRoundResults(activeWorkspaceId, selectedRoundToPublish);
      }
      setPublishSuccessMsg(resp.message || 'Results published successfully to student portal.');
      setShowPublishModal(false);
      setTimeout(() => setPublishSuccessMsg(null), 6000);
      await fetchWorkspaceResults(activeWorkspaceId);
      if (selectedRoundId) {
        await fetchRoundGroupResults(activeWorkspaceId, selectedRoundId);
      }
      await fetchStaffOverview();
    } catch (err) {
      setPublishError(err.message || 'Failed to publish results.');
    } finally {
      setPublishingResults(false);
    }
  };

  // Filter students based on search and status selects
  const filteredStudents = useMemo(() => {
    if (!resultsData?.students) return [];
    return resultsData.students.filter((student) => {
      // 1. Text search
      if (searchTerm.trim()) {
        const term = searchTerm.toLowerCase();
        const matchesName = student.student_name?.toLowerCase().includes(term);
        const matchesRoll = student.roll_number?.toLowerCase().includes(term);
        const matchesEmail = student.student_email?.toLowerCase().includes(term);
        const matchesGroup = student.group_name?.toLowerCase().includes(term) || student.group_code?.toLowerCase().includes(term);
        const matchesTopic = student.project_topic?.toLowerCase().includes(term);
        if (!matchesName && !matchesRoll && !matchesEmail && !matchesGroup && !matchesTopic) {
          return false;
        }
      }

      // 2. Final Result Status filter
      if (filterFinalStatus !== 'ALL') {
        const sStatus = student.final_result_status;
        if (filterFinalStatus === 'PASSED' && sStatus !== 'PASSED' && sStatus !== 'PASS') {
          return false;
        } else if (filterFinalStatus === 'FAILED' && sStatus !== 'FAILED' && sStatus !== 'FAIL') {
          return false;
        } else if (filterFinalStatus !== 'PASSED' && filterFinalStatus !== 'FAILED' && sStatus !== filterFinalStatus) {
          return false;
        }
      }

      // 3. Completion Status filter
      if (filterCompletion !== 'ALL' && student.review_completion_status !== filterCompletion) {
        return false;
      }

      return true;
    });
  }, [resultsData, searchTerm, filterFinalStatus, filterCompletion]);

  const rounds = resultsData?.rounds || [];
  const summary = resultsData?.summary;

  const handleResetFilters = () => {
    setSearchTerm('');
    setFilterFinalStatus('ALL');
    setFilterCompletion('ALL');
  };

  const formatReviewDate = (dateStr) => {
    if (!dateStr) return '—';
    try {
      return new Date(dateStr).toLocaleDateString(undefined, {
        month: 'short',
        day: 'numeric',
        year: 'numeric',
      });
    } catch {
      return dateStr;
    }
  };

  return (
    <div className="space-y-6">
      {/* 1. HEADER SECTION */}
      <div className="flex flex-col md:flex-row justify-between items-start md:items-center gap-4 border-b border-[#1B262E] pb-5">
        <div>
          <div className="flex items-center gap-3">
            <h1 className="text-2xl font-bold text-slate-100 font-sans tracking-tight">
              Academic Results & Student Marks
            </h1>
            <span className="text-[11px] font-mono px-2.5 py-0.5 rounded-full bg-teal-500/15 text-teal-300 border border-teal-500/30">
              Individual Grading Ledger
            </span>
          </div>
          <p className="text-xs text-slate-400 font-sans mt-1">
            Authoritative results center tracking individual student marks, teacher feedback, and completion across all review rounds.
          </p>
        </div>

        {/* Action Controls: Workspace Selector & CSV Export */}
        <div className="flex flex-wrap items-center gap-3 w-full md:w-auto">
          {/* Workspace Dropdown */}
          <div className="flex items-center gap-2">
            <label className="text-[11px] font-mono uppercase text-slate-400 whitespace-nowrap">Workspace:</label>
            <select
              value={activeWorkspaceId}
              onChange={(e) => setActiveWorkspaceId(e.target.value)}
              disabled={loadingWorkspaces}
              className="bg-[#11181C] border border-[#1B262E] rounded-lg px-3 py-1.5 text-xs text-slate-200 font-sans focus:outline-none focus:border-teal-500 min-w-[180px]"
            >
              {workspaces.length === 0 && <option value="">No managed workspaces</option>}
              {workspaces.map((ws) => (
                <option key={ws.id} value={ws.id}>
                  {ws.name || ws.title} (#{ws.id})
                </option>
              ))}
            </select>
          </div>

          {/* Export Workspace CSV Button */}
          <button
            onClick={handleExportCsv}
            disabled={exportingCsv || !activeWorkspaceId || !resultsData?.students?.length}
            className="px-3.5 py-1.5 text-xs font-sans rounded-lg bg-[#11181C] text-slate-200 border border-[#1B262E] hover:bg-[#1B262E] disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-2 transition-colors whitespace-nowrap"
          >
            {exportingCsv ? (
              <>
                <div className="w-3.5 h-3.5 border-2 border-slate-200 border-t-transparent rounded-full animate-spin" />
                <span>Exporting CSV...</span>
              </>
            ) : (
              <>
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-4l-4 4m0 0l-4-4m4 4V4" />
                </svg>
                <span>Export CSV</span>
              </>
            )}
          </button>

          {/* Publish / Release Results Button */}
          <button
            onClick={() => handleOpenPublishModal('ALL')}
            disabled={loadingResults || !activeWorkspaceId || !resultsData?.students?.length}
            className="px-4 py-1.5 text-xs font-sans rounded-lg bg-teal-500 text-slate-950 font-bold hover:bg-teal-400 disabled:opacity-50 disabled:cursor-not-allowed flex items-center gap-2 transition-colors shadow-teal-glow whitespace-nowrap"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
            </svg>
            <span>Publish / Release Results</span>
          </button>
        </div>
      </div>

      {/* Sub-view Navigation Tabs */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-hairline pb-3">
        <div className="flex flex-wrap items-center gap-2">
          {[
            { id: 'overview', label: 'Results Overview' },
            { id: 'groups', label: 'Group-wise Results' },
            { id: 'marks', label: 'Marks Entry' },
            { id: 'ledger', label: 'Full Workspace Ledger' },
          ].map((tab) => (
            <button
              key={tab.id}
              type="button"
              onClick={() => setActiveSubView(tab.id)}
              className={`px-3.5 py-1.5 rounded-lg text-xs font-medium transition-colors border ${
                activeSubView === tab.id
                  ? 'bg-accent-subtle text-accent border-accent-border font-semibold'
                  : 'bg-surface text-ink-secondary border-hairline hover:text-ink'
              }`}
            >
              {tab.label}
            </button>
          ))}
        </div>

        {(activeSubView === 'groups' || activeSubView === 'marks') && rounds.length > 0 && (
          <div className="flex items-center gap-2">
            <label className="text-[11px] font-mono uppercase text-ink-muted">Round:</label>
            <select
              value={selectedRoundId || ''}
              onChange={(e) => setSelectedRoundId(Number(e.target.value))}
              className="bg-surface border border-hairline rounded-lg px-3 py-1.5 text-xs text-ink font-sans outline-none focus:border-accent"
            >
              {rounds.map((r) => (
                <option key={r.id} value={r.id}>
                  {r.title} (Max {r.max_score})
                </option>
              ))}
            </select>
          </div>
        )}
      </div>

      {/* SCREEN 1: STAFF RESULTS OVERVIEW */}
      {activeSubView === 'overview' && (
        <div className="space-y-5">
          {/* Overview Controls & Academic Year Selector */}
          <div className="bg-surface border border-hairline rounded-xl p-4 flex flex-wrap items-center justify-between gap-3">
            <div className="flex flex-wrap items-center gap-2.5">
              <select
                aria-label="Academic Year"
                value={overviewYear}
                onChange={(e) => setOverviewYear(e.target.value)}
                className="bg-canvas border border-hairline rounded-lg px-3 py-1.5 text-xs text-ink outline-none focus:border-accent"
              >
                <option value="ALL">All Academic Years</option>
                {(overviewData?.academic_years || []).map((yr) => (
                  <option key={yr} value={yr}>{yr}</option>
                ))}
              </select>

              <select
                aria-label="Result Status Filter"
                value={overviewStatus}
                onChange={(e) => setOverviewStatus(e.target.value)}
                className="bg-canvas border border-hairline rounded-lg px-3 py-1.5 text-xs text-ink outline-none focus:border-accent"
              >
                <option value="ALL">All Statuses</option>
                <option value="DRAFT">Draft</option>
                <option value="UNDER_REVIEW">Under Review</option>
                <option value="APPROVED">Approved</option>
                <option value="PUBLISHED">Published</option>
                <option value="CORRECTED">Corrected</option>
              </select>

              <div className="flex items-center gap-1.5">
                <input
                  type="text"
                  value={overviewSearch}
                  onChange={(e) => setOverviewSearch(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && fetchStaffOverview()}
                  placeholder="Search workspace or round..."
                  className="bg-canvas border border-hairline rounded-lg px-3 py-1.5 text-xs text-ink placeholder:text-ink-muted outline-none focus:border-accent min-w-[200px]"
                />
                <button
                  type="button"
                  onClick={fetchStaffOverview}
                  className="px-3 py-1.5 text-xs font-medium rounded-lg bg-subtle hover:bg-surface text-ink border border-hairline"
                >
                  Filter
                </button>
              </div>
            </div>

            <button
              type="button"
              onClick={() => {
                setNewRoundWsId(activeWorkspaceId || workspaces[0]?.id || '');
                setNewRoundError(null);
                setShowNewRoundModal(true);
              }}
              className="px-3.5 py-1.5 text-xs font-semibold rounded-lg bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950"
            >
              + New Review Round
            </button>
          </div>

          {/* Overview KPIs */}
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-4">
            <div className="bg-surface border border-hairline rounded-xl p-4">
              <div className="text-[11px] font-mono uppercase text-ink-muted">Active Review Rounds</div>
              <div className="text-2xl font-bold font-mono text-ink mt-1">
                {loadingOverview ? '...' : overviewData?.kpis?.active_rounds ?? 0}
              </div>
            </div>
            <div className="bg-surface border border-hairline rounded-xl p-4">
              <div className="text-[11px] font-mono uppercase text-ink-muted">Pending Evaluations</div>
              <div className="text-2xl font-bold font-mono text-amber-700 dark:text-amber-300 mt-1">
                {loadingOverview ? '...' : overviewData?.kpis?.pending_evaluations ?? 0}
              </div>
            </div>
            <div className="bg-surface border border-hairline rounded-xl p-4">
              <div className="text-[11px] font-mono uppercase text-ink-muted">Approved Results</div>
              <div className="text-2xl font-bold font-mono text-sky-700 dark:text-sky-300 mt-1">
                {loadingOverview ? '...' : overviewData?.kpis?.approved_results ?? 0}
              </div>
            </div>
            <div className="bg-surface border border-hairline rounded-xl p-4">
              <div className="text-[11px] font-mono uppercase text-ink-muted">Published Results</div>
              <div className="text-2xl font-bold font-mono text-accent mt-1">
                {loadingOverview ? '...' : overviewData?.kpis?.published_results ?? 0}
              </div>
            </div>
          </div>

          {/* Workspace Results Listing Table */}
          <div className="bg-surface border border-hairline rounded-xl overflow-hidden">
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="bg-sidebar border-b border-hairline text-ink-secondary font-mono text-[10px] uppercase">
                  <tr>
                    <th className="py-3 px-4">Workspace</th>
                    <th className="py-3 px-4">Evaluation Round</th>
                    <th className="py-3 px-4 text-center">Groups</th>
                    <th className="py-3 px-4 text-center">Students</th>
                    <th className="py-3 px-4">Evaluation Progress</th>
                    <th className="py-3 px-4">Result Status</th>
                    <th className="py-3 px-4">Last Updated</th>
                    <th className="py-3 px-4 text-right">Actions</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-hairline">
                  {loadingOverview ? (
                    <tr>
                      <td colSpan={8} className="py-10 text-center text-ink-muted">
                        Loading workspace evaluation records...
                      </td>
                    </tr>
                  ) : (overviewData?.records || []).length === 0 ? (
                    <tr>
                      <td colSpan={8} className="py-10 text-center text-ink-secondary">
                        No evaluation rounds match the selected filters.
                      </td>
                    </tr>
                  ) : (
                    (overviewData?.records || []).map((rec) => (
                      <tr key={`${rec.workspace_id}-${rec.round_id}`} className="hover:bg-subtle/40">
                        <td className="py-3 px-4">
                          <div className="font-mono text-[11px] font-semibold text-accent">{rec.workspace_id}</div>
                          <div className="font-medium text-ink">{rec.workspace_name}</div>
                        </td>
                        <td className="py-3 px-4">
                          <div className="font-medium text-ink">{rec.round_title}</div>
                          <div className="text-[11px] font-mono text-ink-muted">Max {rec.max_score} · {rec.term}</div>
                        </td>
                        <td className="py-3 px-4 text-center font-mono text-ink">{rec.groups_count}</td>
                        <td className="py-3 px-4 text-center font-mono text-ink">{rec.students_count}</td>
                        <td className="py-3 px-4 min-w-[140px]">
                          <div className="flex items-center justify-between text-[11px] font-mono text-ink-secondary mb-1">
                            <span>{rec.evaluated_count}/{rec.students_count}</span>
                            <span>{rec.evaluation_progress}%</span>
                          </div>
                          <div className="w-full h-1.5 rounded-full bg-subtle overflow-hidden">
                            <div
                              className="h-full bg-accent rounded-full"
                              style={{ width: `${rec.evaluation_progress}%` }}
                            />
                          </div>
                        </td>
                        <td className="py-3 px-4">
                          <span className="inline-flex px-2 py-0.5 rounded text-[10px] font-mono font-semibold bg-accent-subtle text-accent border border-accent-border">
                            {rec.result_status.replace('_', ' ')}
                          </span>
                        </td>
                        <td className="py-3 px-4 font-mono text-[11px] text-ink-muted">
                          {rec.last_updated ? formatReviewDate(rec.last_updated) : '—'}
                        </td>
                        <td className="py-3 px-4 text-right space-x-2 whitespace-nowrap">
                          <button
                            type="button"
                            onClick={() => handleOpenRoundView(rec.workspace_id, rec.round_id, 'groups')}
                            className="px-2.5 py-1 text-[11px] font-medium rounded bg-accent-subtle text-accent border border-accent-border hover:opacity-90"
                          >
                            Group Results
                          </button>
                          <button
                            type="button"
                            onClick={() => handleOpenRoundView(rec.workspace_id, rec.round_id, 'marks')}
                            className="px-2.5 py-1 text-[11px] font-medium rounded bg-subtle text-ink border border-hairline hover:bg-surface"
                          >
                            Marks
                          </button>
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {/* SCREEN 2: GROUP-WISE WORKSPACE RESULTS */}
      {activeSubView === 'groups' && (
        <StaffGroupResultsPanel
          workspaceId={activeWorkspaceId}
          roundId={selectedRoundId}
          roundData={roundGroupData}
          loading={loadingRoundGroup}
          onOpenMarksEntry={() => setActiveSubView('marks')}
          onOpenPublishModal={(rId) => handleOpenPublishModal(rId)}
          onRefresh={async () => {
            if (activeWorkspaceId && selectedRoundId) {
              await fetchRoundGroupResults(activeWorkspaceId, selectedRoundId);
            }
            await fetchWorkspaceResults(activeWorkspaceId);
            await fetchStaffOverview();
          }}
        />
      )}

      {/* SCREEN 3: MARKS ENTRY & COMPONENT CONFIG WORKBENCH */}
      {activeSubView === 'marks' && (
        <StaffMarksEntryWorkbench
          workspaceId={activeWorkspaceId}
          roundId={selectedRoundId}
          roundData={roundGroupData}
          onBackToGroups={() => setActiveSubView('groups')}
          onRefresh={async () => {
            if (activeWorkspaceId && selectedRoundId) {
              await fetchRoundGroupResults(activeWorkspaceId, selectedRoundId);
            }
            await fetchWorkspaceResults(activeWorkspaceId);
            await fetchStaffOverview();
          }}
        />
      )}

      {activeSubView === 'ledger' && (
        <>

      {/* Publish Success Banner */}
      {publishSuccessMsg && (
        <div className="p-3.5 rounded-lg bg-emerald-500/15 border border-emerald-500/40 text-emerald-200 text-xs font-sans flex items-center justify-between">
          <div className="flex items-center gap-2.5">
            <svg className="w-4 h-4 text-emerald-400 shrink-0" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m6 2a9 9 0 11-18 0 9 9 0 0118 0z" />
            </svg>
            <span className="font-medium">{publishSuccessMsg}</span>
          </div>
          <button onClick={() => setPublishSuccessMsg(null)} className="text-emerald-400 hover:text-emerald-200 ml-3">
            ✕
          </button>
        </div>
      )}

      {/* Export Success Banner */}
      {exportSuccessMsg && (
        <div className="p-3 rounded-lg bg-emerald-500/10 border border-emerald-500/30 text-emerald-300 text-xs font-sans flex items-center justify-between">
          <div className="flex items-center gap-2">
            <svg className="w-4 h-4 text-emerald-400" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M5 13l4 4L19 7" />
            </svg>
            <span>{exportSuccessMsg}</span>
          </div>
          <button onClick={() => setExportSuccessMsg(null)} className="text-emerald-400 hover:text-emerald-200">
            ✕
          </button>
        </div>
      )}

      {/* Error Alert */}
      {resultsError && (
        <div className="p-3.5 rounded-lg bg-rose-500/10 border border-rose-500/30 text-rose-300 text-xs font-sans flex items-center justify-between">
          <span>{resultsError}</span>
          <button onClick={() => fetchWorkspaceResults(activeWorkspaceId)} className="underline font-mono text-[11px] hover:text-rose-200">
            Retry
          </button>
        </div>
      )}

      {/* Weight Configuration Warning (when weights != 100%) */}
      {resultsData?.weight_warning && (
        <div
          role="alert"
          data-testid="staff-weight-warning"
          className="p-3.5 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-200 text-xs font-sans flex items-center justify-between gap-2"
        >
          <span>
            <strong>Weight Configuration Notice:</strong> {resultsData.weight_warning} Weighted totals are calculated out of{' '}
            {resultsData.total_weight_configured}% configured weight.
          </span>
        </div>
      )}

      {/* 2. SUMMARY METRIC CARDS */}
      {summary && (
        <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-5 gap-3.5">
          {/* Total Students */}
          <div className="bg-[#11181C] rounded-xl border border-[#1B262E] p-3.5 flex flex-col justify-between">
            <span className="text-[11px] font-sans text-slate-400 uppercase tracking-wider">Total Students</span>
            <div className="text-xl font-bold font-mono text-slate-100 mt-1">
              {summary.total_students}
            </div>
            <span className="text-[10px] text-slate-500 mt-0.5">Enrolled individual students</span>
          </div>

          {/* Total Groups */}
          <div className="bg-[#11181C] rounded-xl border border-[#1B262E] p-3.5 flex flex-col justify-between">
            <span className="text-[11px] font-sans text-slate-400 uppercase tracking-wider">Total Groups</span>
            <div className="text-xl font-bold font-mono text-teal-300 mt-1">
              {summary.total_groups}
            </div>
            <span className="text-[10px] text-slate-500 mt-0.5">Active workspace groups</span>
          </div>

          {/* Completed Evaluations */}
          <div className="bg-[#11181C] rounded-xl border border-[#1B262E] p-3.5 flex flex-col justify-between">
            <span className="text-[11px] font-sans text-slate-400 uppercase tracking-wider">Fully Evaluated</span>
            <div className="text-xl font-bold font-mono text-emerald-300 mt-1">
              {summary.completed_students} <span className="text-xs text-slate-400 font-normal">/ {summary.total_students}</span>
            </div>
            <span className="text-[10px] text-slate-500 mt-0.5">
              {summary.total_students > 0 ? Math.round((summary.completed_students / summary.total_students) * 100) : 0}% completed
            </span>
          </div>

          {/* Average Percentage */}
          <div className="bg-[#11181C] rounded-xl border border-[#1B262E] p-3.5 flex flex-col justify-between">
            <span className="text-[11px] font-sans text-slate-400 uppercase tracking-wider">Avg Workspace Score</span>
            <div className="text-xl font-bold font-mono text-sky-300 mt-1">
              {summary.average_percentage.toFixed(1)}%
            </div>
            <span className="text-[10px] text-slate-500 mt-0.5">Across all graded rounds</span>
          </div>

          {/* Pass Rate */}
          <div className="bg-[#11181C] rounded-xl border border-[#1B262E] p-3.5 flex flex-col justify-between">
            <span className="text-[11px] font-sans text-slate-400 uppercase tracking-wider">Pass Rate</span>
            <div className="text-xl font-bold font-mono text-indigo-300 mt-1">
              {summary.pass_rate.toFixed(1)}%
            </div>
            <span className="text-[10px] text-slate-500 mt-0.5">Score threshold ≥ 50%</span>
          </div>
        </div>
      )}

      {/* 3. SEARCH & FILTER TOOLBAR */}
      <div className="bg-[#11181C] rounded-xl border border-[#1B262E] p-3.5 flex flex-col sm:flex-row items-stretch sm:items-center justify-between gap-3">
        {/* Search Input */}
        <div className="relative flex-1 max-w-md">
          <div className="absolute inset-y-0 left-0 pl-3 flex items-center pointer-events-none text-slate-500">
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" />
            </svg>
          </div>
          <input
            type="text"
            value={searchTerm}
            onChange={(e) => setSearchTerm(e.target.value)}
            placeholder="Search student, roll #, group, or project topic..."
            className="w-full pl-9 pr-8 py-1.5 bg-[#0B0F12] border border-[#1B262E] rounded-lg text-xs text-slate-200 placeholder-slate-500 font-sans focus:outline-none focus:border-teal-500"
          />
          {searchTerm && (
            <button
              onClick={() => setSearchTerm('')}
              className="absolute inset-y-0 right-0 pr-3 flex items-center text-slate-500 hover:text-slate-300"
            >
              ✕
            </button>
          )}
        </div>

        {/* Status Dropdowns */}
        <div className="flex flex-wrap items-center gap-2">
          {/* Final Result Status */}
          <div className="flex items-center gap-1.5">
            <span className="text-[10px] font-mono uppercase text-slate-400">Result:</span>
            <select
              value={filterFinalStatus}
              onChange={(e) => setFilterFinalStatus(e.target.value)}
              className="bg-[#0B0F12] border border-[#1B262E] rounded px-2.5 py-1.5 text-xs text-slate-200 font-sans focus:outline-none focus:border-teal-500"
            >
              <option value="ALL">All Results</option>
              <option value="PASSED">Passed</option>
              <option value="FAILED">Failed</option>
              <option value="INCOMPLETE">Incomplete</option>
              <option value="PENDING">Pending</option>
            </select>
          </div>

          {/* Completion Status */}
          <div className="flex items-center gap-1.5">
            <span className="text-[10px] font-mono uppercase text-slate-400">Review:</span>
            <select
              value={filterCompletion}
              onChange={(e) => setFilterCompletion(e.target.value)}
              className="bg-[#0B0F12] border border-[#1B262E] rounded px-2.5 py-1.5 text-xs text-slate-200 font-sans focus:outline-none focus:border-teal-500"
            >
              <option value="ALL">All Completion</option>
              <option value="COMPLETED">Completed</option>
              <option value="IN_PROGRESS">In Progress</option>
              <option value="PENDING">Pending</option>
            </select>
          </div>

          {(searchTerm || filterFinalStatus !== 'ALL' || filterCompletion !== 'ALL') && (
            <button
              onClick={handleResetFilters}
              className="px-2.5 py-1 text-xs font-sans rounded bg-rose-500/10 text-rose-300 border border-rose-500/30 hover:bg-rose-500/20 transition-colors"
            >
              Reset
            </button>
          )}
        </div>
      </div>

      {/* 4. DYNAMIC RESULTS LEDGER TABLE */}
      <div className="bg-[#11181C] rounded-xl border border-[#1B262E] overflow-hidden shadow-card-subtle">
        {/* Table Subheader */}
        <div className="px-4 py-2.5 border-b border-hairline bg-subtle flex items-center justify-between text-xs font-sans text-ink-secondary">
          <div>
            Showing <span className="font-mono font-semibold text-ink">{filteredStudents.length}</span> individual student rows
            {resultsData?.workspace_name && (
              <span> in <strong className="text-accent font-semibold">{resultsData.workspace_name}</strong></span>
            )}
          </div>
          <div className="text-[11px] font-mono text-ink-muted">
            {rounds.length} review {rounds.length === 1 ? 'round' : 'rounds'} configured
          </div>
        </div>

        {loadingResults ? (
          <div className="py-24 text-center space-y-3">
            <div className="inline-block w-6 h-6 border-2 border-teal-400 border-t-transparent rounded-full animate-spin" />
            <p className="text-xs font-sans text-slate-400">Loading student grading ledger...</p>
          </div>
        ) : filteredStudents.length === 0 ? (
          <div className="py-20 text-center space-y-2 border border-dashed border-[#1B262E] m-4 rounded-xl">
            <p className="text-xs font-sans text-slate-400">
              No student records found matching the specified filters.
            </p>
            {(searchTerm || filterFinalStatus !== 'ALL' || filterCompletion !== 'ALL') && (
              <button onClick={handleResetFilters} className="text-xs font-sans text-teal-400 hover:underline">
                Clear filters
              </button>
            )}
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full text-left text-xs font-sans">
              <thead className="bg-[#0B0F12] text-slate-400 text-[11px] uppercase tracking-wider border-b border-[#1B262E] font-mono">
                <tr>
                  {/* Fixed Columns */}
                  <th className="py-3 px-3">Group #</th>
                  <th className="py-3 px-3">Group Name</th>
                  <th className="py-3 px-3">Project Topic</th>
                  <th className="py-3 px-3">Student Name</th>
                  <th className="py-3 px-3">Roll Number</th>

                  {/* Dynamically Generated Round Columns */}
                  {rounds.map((round) => (
                    <th key={round.id} className="py-3 px-3 text-center border-l border-[#1B262E] bg-[#0A1014]">
                      <div className="flex flex-col items-center gap-1">
                        <span className="text-teal-300 font-bold">{round.title}</span>
                        <div className="flex items-center gap-1.5 flex-wrap justify-center">
                          <span className="text-[10px] text-slate-400 font-normal">
                            Max: {round.max_score} · Wt: {round.weight ?? 20}%
                          </span>
                          {round.is_released ? (
                            <span className="px-1.5 py-0.5 rounded text-[9px] font-mono font-bold bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                              Published
                            </span>
                          ) : round.graded_count > 0 ? (
                            <button
                              onClick={(e) => {
                                e.stopPropagation();
                                handleOpenPublishModal(round.id);
                              }}
                              className="px-1.5 py-0.5 rounded text-[9px] font-mono font-bold bg-amber-500/20 text-amber-300 border border-amber-500/40 hover:bg-amber-500/30 transition-colors"
                              title="Click to release results for this round"
                            >
                              Draft ({round.graded_count}) • Release
                            </button>
                          ) : (
                            <span className="px-1.5 py-0.5 rounded text-[9px] font-mono bg-slate-800 text-slate-400 border border-slate-700">
                              Pending
                            </span>
                          )}
                        </div>
                      </div>
                    </th>
                  ))}

                  {/* Summary Columns */}
                  <th className="py-3 px-3 text-center border-l border-[#1B262E]">Total Marks</th>
                  <th className="py-3 px-3 text-center">Percentage</th>
                  <th className="py-3 px-3 text-center">Completion</th>
                  <th className="py-3 px-3 text-center">Final Result</th>
                  <th className="py-3 px-3 text-right">Inspect</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-[#1B262E]">
                {filteredStudents.map((student, idx) => {
                  const isFirstInGroup = idx === 0 || filteredStudents[idx - 1].group_id !== student.group_id;
                  const groupNumDisplay = student.group_number ? `#${student.group_number}` : (student.group_code || `#${student.group_id}`);
                  return (
                    <tr
                      key={`${student.group_id}-${student.student_id}`}
                      className={`hover:bg-[#162026] transition-colors group cursor-pointer ${isFirstInGroup && idx !== 0 ? 'border-t-2 border-[#1E2C35]' : ''}`}
                      onClick={() => setInspectStudent(student)}
                    >
                      {/* Group Code */}
                      <td className="py-3 px-3 font-mono text-slate-400 whitespace-nowrap text-[11px]">
                        {isFirstInGroup ? groupNumDisplay : ''}
                      </td>

                      {/* Group Name */}
                      <td className="py-3 px-3 font-medium text-slate-200 whitespace-nowrap">
                        {isFirstInGroup ? student.group_name : ''}
                      </td>

                      {/* Project Topic */}
                      <td className="py-3 px-3 text-slate-300 max-w-xs truncate" title={student.project_topic}>
                        {isFirstInGroup ? student.project_topic : ''}
                      </td>

                      {/* Student Name */}
                      <td className="py-3 px-3">
                        <div className="flex flex-col">
                          <span className="font-semibold text-slate-100 group-hover:text-teal-300 transition-colors whitespace-nowrap">
                            {student.student_name}
                          </span>
                          <span className="text-[10px] font-mono text-slate-500 truncate max-w-[150px]">
                            {student.student_email}
                          </span>
                        </div>
                      </td>

                      {/* Roll Number */}
                      <td className="py-3 px-3 font-mono text-teal-400 whitespace-nowrap text-[11px]">
                        {student.roll_number}
                      </td>

                      {/* Dynamic Round Columns */}
                      {rounds.map((round) => {
                        const rRes = student.rounds[String(round.id)];
                        const isGraded = rRes && rRes.score !== null;
                        const isPublished = isGraded && rRes.is_released;
                        return (
                          <td
                            key={round.id}
                            className="py-3 px-3 text-center border-l border-[#1B262E] whitespace-nowrap"
                          >
                            {isGraded ? (
                              <div className="flex flex-col items-center">
                                <span className={`font-mono font-bold text-[12px] ${isPublished ? 'text-emerald-300' : 'text-amber-300'}`}>
                                  {rRes.score.toFixed(1)}{' '}
                                  <span className="text-[10px] text-slate-500 font-normal">/ {rRes.max_score}</span>
                                </span>
                                <div className="mt-0.5">
                                  <span className={`text-[9px] font-mono px-1.5 py-0.2 rounded font-semibold ${
                                    isPublished 
                                      ? 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30' 
                                      : 'bg-amber-500/15 text-amber-400 border border-amber-500/30'
                                  }`}>
                                    {isPublished ? 'Published' : 'Draft'}
                                  </span>
                                </div>
                                {rRes.feedback && (
                                  <span className="text-[10px] text-teal-400 truncate max-w-[110px] mt-0.5" title={rRes.feedback}>
                                    "{rRes.feedback}"
                                  </span>
                                )}
                              </div>
                            ) : (
                              <div className="flex flex-col items-center">
                                <span className="text-slate-600 font-mono text-xs">—</span>
                                <span className="text-[9px] font-mono text-slate-500 uppercase">
                                  {rRes?.status || 'Pending'}
                                </span>
                              </div>
                            )}
                          </td>
                        );
                      })}

                      {/* Individual Weighted & Raw Total Marks */}
                      <td className="py-3 px-3 text-center border-l border-[#1B262E] font-mono whitespace-nowrap">
                        <div className="font-bold text-slate-100">
                          {(student.weighted_total ?? student.total_marks).toFixed(1)}{' '}
                          <span className="text-[10px] text-slate-500 font-normal">
                            / {(student.weighted_max_possible ?? student.max_marks).toFixed(1)}%
                          </span>
                        </div>
                        <div className="text-[10px] text-slate-500">
                          Raw: {student.total_marks.toFixed(1)}/{student.max_marks.toFixed(1)}
                        </div>
                      </td>

                      {/* Percentage */}
                      <td className="py-3 px-3 text-center font-mono font-semibold whitespace-nowrap">
                        <span className={student.percentage >= 50 ? 'text-teal-300' : 'text-rose-400'}>
                          {student.percentage.toFixed(1)}%
                        </span>
                      </td>

                      {/* Review Completion Status */}
                      <td className="py-3 px-3 text-center whitespace-nowrap">
                        {student.review_completion_status === 'COMPLETED' ? (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded bg-emerald-500/15 text-emerald-300 border border-emerald-500/30">
                            Completed
                          </span>
                        ) : student.review_completion_status === 'IN_PROGRESS' ? (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded bg-sky-500/15 text-sky-300 border border-sky-500/30">
                            In Progress
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700">
                            Pending
                          </span>
                        )}
                      </td>

                      {/* Final Result Status */}
                      <td className="py-3 px-3 text-center whitespace-nowrap">
                        {student.final_result_status === 'PASSED' ? (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono px-2.5 py-0.5 rounded font-bold bg-emerald-500/20 text-emerald-300 border border-emerald-500/40">
                            PASSED
                          </span>
                        ) : student.final_result_status === 'FAILED' ? (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono px-2.5 py-0.5 rounded font-bold bg-rose-500/20 text-rose-300 border border-rose-500/40">
                            FAILED
                          </span>
                        ) : student.final_result_status === 'INCOMPLETE' ? (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded bg-amber-500/15 text-amber-300 border border-amber-500/30">
                            INCOMPLETE
                          </span>
                        ) : (
                          <span className="inline-flex items-center gap-1 text-[10px] font-mono px-2 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700">
                            PENDING
                          </span>
                        )}
                      </td>

                      {/* Inspect Arrow */}
                      <td className="py-3 px-3 text-right text-slate-500 group-hover:text-teal-400 transition-colors">
                        <button
                          onClick={(e) => {
                            e.stopPropagation();
                            setInspectStudent(student);
                          }}
                          className="px-2 py-1 rounded bg-[#11181C] hover:bg-teal-500/20 text-[11px] font-mono text-slate-300 hover:text-teal-300 border border-[#1B262E]"
                        >
                          View
                        </button>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* 5. INDIVIDUAL STUDENT SCORECARD MODAL */}
      {inspectStudent && (
        <div className="fixed inset-0 z-50 overflow-hidden flex items-center justify-center p-4 bg-black/75 backdrop-blur-sm">
          <div className="relative w-full max-w-3xl bg-[#0B0F12] border border-[#1B262E] rounded-2xl shadow-2xl overflow-hidden flex flex-col max-h-[90vh]">
            {/* Modal Header */}
            <div className="px-6 py-4 border-b border-[#1B262E] bg-[#11181C] flex items-center justify-between">
              <div>
                <span className="text-[10px] font-mono uppercase text-teal-400">
                  Individual Student Performance Card
                </span>
                <h3 className="text-lg font-bold text-slate-100 font-sans mt-0.5">
                  {inspectStudent.student_name}
                </h3>
                <div className="flex items-center gap-3 text-xs text-slate-400 font-mono mt-0.5">
                  <span>Roll: {inspectStudent.roll_number}</span>
                  <span>•</span>
                  <span>{inspectStudent.group_name} ({inspectStudent.group_code})</span>
                </div>
              </div>

              <div className="flex items-center gap-3">
                <span className="text-sm font-mono font-bold text-teal-300 bg-teal-500/15 px-3 py-1 rounded-lg border border-teal-500/30">
                  {inspectStudent.percentage.toFixed(1)}% ({inspectStudent.total_marks} / {inspectStudent.max_marks})
                </span>
                <button
                  onClick={() => setInspectStudent(null)}
                  className="p-1 rounded-lg hover:bg-[#1B262E] text-slate-400 hover:text-slate-200 transition-colors"
                >
                  ✕
                </button>
              </div>
            </div>

            {/* Modal Body: Round Breakdown */}
            <div className="p-6 overflow-y-auto space-y-4 text-xs font-sans">
              <div className="p-3 rounded-xl bg-[#11181C] border border-[#1B262E] flex justify-between items-center">
                <div>
                  <span className="text-[10px] font-mono uppercase text-slate-500">Project Topic</span>
                  <div className="text-sm font-medium text-slate-200 mt-0.5">{inspectStudent.project_topic}</div>
                </div>
                <div className="text-right">
                  <span className="text-[10px] font-mono uppercase text-slate-500">Result Standing</span>
                  <div className="mt-0.5 font-bold font-mono">
                    <span className={inspectStudent.final_result_status === 'PASSED' ? 'text-emerald-400' : 'text-rose-400'}>
                      {inspectStudent.final_result_status}
                    </span>
                  </div>
                </div>
              </div>

              <h4 className="text-xs font-mono uppercase text-slate-400 tracking-wider pt-2">
                Review Rounds Breakdown
              </h4>

              <div className="space-y-3">
                {rounds.map((round) => {
                  const rRes = inspectStudent.rounds[String(round.id)];
                  const isGraded = rRes && rRes.score !== null;
                  return (
                    <div
                      key={round.id}
                      className="p-4 rounded-xl bg-[#11181C] border border-[#1B262E] space-y-2.5"
                    >
                      <div className="flex items-center justify-between">
                        <div className="flex items-center gap-2">
                          <span className="font-bold text-slate-200 font-sans text-sm">{round.title}</span>
                          <span className="text-[10px] font-mono text-slate-500">Order #{round.order_index}</span>
                          {isGraded && (
                            <span className={`text-[10px] font-mono px-2 py-0.5 rounded font-semibold ${
                              rRes.is_released 
                                ? 'bg-emerald-500/15 text-emerald-300 border border-emerald-500/30' 
                                : 'bg-amber-500/15 text-amber-300 border border-amber-500/30'
                            }`}>
                              {rRes.is_released ? 'Published' : 'Draft (Unpublished)'}
                            </span>
                          )}
                        </div>
                        <div className="flex items-center gap-2">
                          {isGraded ? (
                            <>
                              <span className="font-mono font-bold text-teal-300 text-sm">
                                {rRes.score.toFixed(1)} <span className="text-slate-500 text-xs font-normal">/ {rRes.max_score}</span>
                              </span>
                              {!rRes.is_released && (
                                <button
                                  onClick={() => handleOpenPublishModal(round.id)}
                                  className="px-2 py-1 text-[10px] font-mono font-bold rounded bg-teal-500/20 text-teal-300 border border-teal-500/40 hover:bg-teal-500/30 transition-colors"
                                >
                                  Release Round
                                </button>
                              )}
                            </>
                          ) : (
                            <span className="text-[10px] font-mono uppercase px-2 py-0.5 rounded bg-slate-800 text-slate-400 border border-slate-700">
                              {rRes?.status || 'Unrated'}
                            </span>
                          )}
                        </div>
                      </div>

                      {/* Review details */}
                      <div className="grid grid-cols-2 gap-2 text-[11px] font-mono text-slate-400 pt-1 border-t border-[#1B262E]/60">
                        <div>
                          <span className="text-slate-500">Evaluator:</span>{' '}
                          <span className="text-slate-300">{rRes?.reviewer_name || 'N/A'}</span>
                        </div>
                        <div>
                          <span className="text-slate-500">Evaluation Date:</span>{' '}
                          <span className="text-slate-300">{formatReviewDate(rRes?.review_date)}</span>
                        </div>
                      </div>

                      {/* Individual Teacher Feedback */}
                      {rRes?.feedback ? (
                        <div className="mt-2 p-3 rounded-lg bg-[#080C0E] border border-[#1B262E] space-y-1">
                          <span className="text-[10px] font-mono uppercase text-teal-400">Teacher Feedback</span>
                          <p className="text-xs text-slate-200 font-sans whitespace-pre-wrap leading-relaxed">
                            {rRes.feedback}
                          </p>
                        </div>
                      ) : (
                        <div className="text-[11px] text-slate-500">No written feedback recorded for this round.</div>
                      )}

                      {Array.isArray(rRes?.history) && rRes.history.length > 0 && (
                        <div className="pt-2 border-t border-[#1B262E]/60 text-[11px] font-mono text-slate-400 space-y-1">
                          <span className="text-[10px] uppercase text-slate-500 block">Result History</span>
                          {rRes.history.map((h, hIdx) => (
                            <div key={hIdx}>
                              {h.event_type === 'CORRECTED'
                                ? `Corrected: ${h.old_score} → ${h.new_score} (${h.reason || 'No reason'})`
                                : `Published: ${h.new_score} marks`}
                            </div>
                          ))}
                        </div>
                      )}
                    </div>
                  );
                })}
              </div>
            </div>

            {/* Modal Footer */}
            <div className="px-6 py-3 border-t border-[#1B262E] bg-[#11181C] flex justify-end">
              <button
                onClick={() => setInspectStudent(null)}
                className="px-4 py-1.5 rounded-lg bg-[#162026] hover:bg-[#1B262E] border border-[#1B262E] text-slate-300 text-xs font-sans transition-colors"
              >
                Close Scorecard
              </button>
            </div>
          </div>
        </div>
      )}
        </>
      )}

      {/* 6. PUBLISH RESULTS CONFIRMATION MODAL */}
      {showPublishModal && (() => {
        const targetRounds = selectedRoundToPublish === 'ALL'
          ? rounds
          : rounds.filter((r) => String(r.id) === String(selectedRoundToPublish));
        
        const totalGradedInScope = targetRounds.reduce((acc, r) => acc + (r.graded_count || 0), 0);
        const totalReleasedInScope = targetRounds.reduce((acc, r) => acc + (r.released_count || 0), 0);
        const totalUnreleasedInScope = Math.max(0, totalGradedInScope - totalReleasedInScope);
        const canPublish = totalGradedInScope > 0 && confirmPublishChecked && !publishingResults;

        return (
          <div className="fixed inset-0 z-50 overflow-hidden flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm">
            <div className="relative w-full max-w-lg bg-[#0B0F12] border border-[#1B262E] rounded-2xl shadow-2xl overflow-hidden flex flex-col">
              {/* Modal Header */}
              <div className="px-6 py-4 border-b border-[#1B262E] bg-[#11181C] flex items-center justify-between">
                <div className="flex items-center gap-2.5">
                  <div className="w-8 h-8 rounded-lg bg-teal-500/10 border border-teal-500/30 flex items-center justify-center text-teal-400">
                    <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 12a3 3 0 11-6 0 3 3 0 016 0z" />
                      <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M2.458 12C3.732 7.943 7.523 5 12 5c4.478 0 8.268 2.943 9.542 7-1.274 4.057-5.064 7-9.542 7-4.477 0-8.268-2.943-9.542-7z" />
                    </svg>
                  </div>
                  <div>
                    <h3 className="text-base font-bold text-slate-100 font-sans">
                      Publish Official Academic Results
                    </h3>
                    <p className="text-[11px] text-slate-400 font-sans">
                      Release verified evaluation marks to student portals
                    </p>
                  </div>
                </div>

                <button
                  onClick={() => setShowPublishModal(false)}
                  disabled={publishingResults}
                  className="p-1 rounded-lg hover:bg-[#1B262E] text-slate-400 hover:text-slate-200 transition-colors"
                >
                  ✕
                </button>
              </div>

              {/* Modal Body */}
              <div className="p-6 space-y-4 text-xs font-sans">
                {publishError && (
                  <div className="p-3 rounded-lg bg-rose-500/15 border border-rose-500/30 text-rose-300 text-xs">
                    {publishError}
                  </div>
                )}

                {/* Scope Selector */}
                <div>
                  <label className="text-slate-300 font-semibold block mb-1">
                    Select Target Evaluation Round:
                  </label>
                  <select
                    value={selectedRoundToPublish}
                    onChange={(e) => {
                      setSelectedRoundToPublish(e.target.value);
                      setConfirmPublishChecked(false);
                      setPublishError(null);
                    }}
                    disabled={publishingResults}
                    className="w-full bg-[#11181C] border border-[#1B262E] rounded-lg px-3 py-2 text-xs text-slate-200 focus:outline-none focus:border-teal-500"
                  >
                    <option value="ALL">All Configured Rounds (Entire Workspace)</option>
                    {rounds.map((r) => (
                      <option key={r.id} value={r.id}>
                        Round {r.order_index}: {r.title} (Max: {r.max_score} pts) — {r.is_released ? 'Already Published' : `${r.graded_count} Graded`}
                      </option>
                    ))}
                  </select>
                </div>

                {/* Scope Metrics Card */}
                <div className="p-4 rounded-xl bg-[#11181C] border border-[#1B262E] space-y-3">
                  <div className="flex items-center justify-between text-[11px] font-mono text-slate-400">
                    <span>Scope:</span>
                    <span className="text-teal-300 font-bold">
                      {selectedRoundToPublish === 'ALL' ? 'All Workspace Rounds' : targetRounds[0]?.title}
                    </span>
                  </div>

                  <div className="grid grid-cols-3 gap-2 text-center pt-2 border-t border-[#1B262E]/60">
                    <div className="p-2 rounded-lg bg-[#0B0F12]">
                      <span className="text-[10px] text-slate-500 block uppercase">Graded Scores</span>
                      <span className="text-base font-bold font-mono text-slate-200">{totalGradedInScope}</span>
                    </div>
                    <div className="p-2 rounded-lg bg-[#0B0F12]">
                      <span className="text-[10px] text-slate-500 block uppercase">Already Live</span>
                      <span className="text-base font-bold font-mono text-emerald-400">{totalReleasedInScope}</span>
                    </div>
                    <div className="p-2 rounded-lg bg-[#0B0F12]">
                      <span className="text-[10px] text-slate-500 block uppercase">To Release</span>
                      <span className="text-base font-bold font-mono text-amber-400">{totalUnreleasedInScope}</span>
                    </div>
                  </div>
                </div>

                {/* Validation Warnings */}
                {totalGradedInScope === 0 ? (
                  <div className="p-3 rounded-lg bg-amber-500/10 border border-amber-500/30 text-amber-300 text-xs">
                    ⚠️ No evaluated grades exist in this round yet. Evaluate student submissions in the Review Queue before publishing.
                  </div>
                ) : totalUnreleasedInScope === 0 ? (
                  <div className="p-3 rounded-lg bg-sky-500/10 border border-sky-500/30 text-sky-300 text-xs">
                    ℹ️ All {totalGradedInScope} graded evaluation marks in this scope are already published. Re-publishing is safe and idempotent.
                  </div>
                ) : (
                  <div className="p-3 rounded-lg bg-teal-500/10 border border-teal-500/30 text-teal-300 text-xs">
                    ✓ {totalUnreleasedInScope} student evaluation results are ready to be published and released.
                  </div>
                )}

                {/* Confirmation Checkbox */}
                <div className="pt-2 flex items-start gap-2.5">
                  <input
                    type="checkbox"
                    id="confirmPublishResultsCheck"
                    checked={confirmPublishChecked}
                    onChange={(e) => setConfirmPublishChecked(e.target.checked)}
                    disabled={totalGradedInScope === 0 || publishingResults}
                    className="mt-0.5 rounded border-slate-700 bg-[#11181C] text-teal-500 focus:ring-0"
                  />
                  <label htmlFor="confirmPublishResultsCheck" className="text-xs text-slate-300 leading-snug cursor-pointer select-none">
                    I confirm that I have reviewed these evaluations, verified assessment validity, and authorize officially releasing these marks to students.
                  </label>
                </div>
              </div>

              {/* Modal Footer */}
              <div className="px-6 py-3 border-t border-[#1B262E] bg-[#11181C] flex justify-end gap-2.5">
                <button
                  type="button"
                  onClick={() => setShowPublishModal(false)}
                  disabled={publishingResults}
                  className="px-4 py-2 rounded-lg bg-[#162026] hover:bg-[#1B262E] border border-[#1B262E] text-slate-300 text-xs font-sans transition-colors"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={handleExecutePublish}
                  disabled={!canPublish}
                  className="px-5 py-2 rounded-lg bg-teal-500 hover:bg-teal-400 disabled:opacity-50 disabled:cursor-not-allowed text-slate-950 font-bold text-xs font-sans transition-all shadow-teal-glow flex items-center gap-2"
                >
                  {publishingResults ? (
                    <>
                      <div className="w-3.5 h-3.5 border-2 border-slate-950 border-t-transparent rounded-full animate-spin" />
                      <span>Releasing Results...</span>
                    </>
                  ) : (
                    <span>Confirm & Release Results</span>
                  )}
                </button>
              </div>
            </div>
          </div>
        );
      })()}

      {/* New Review Round Modal */}
      {showNewRoundModal && (
        <div className="fixed inset-0 z-50 bg-slate-950/75 backdrop-blur-sm flex items-center justify-center p-4">
          <div className="bg-surface border border-hairline rounded-xl w-full max-w-md p-5 space-y-4">
            <h3 className="text-base font-semibold text-ink">Create New Review Round</h3>
            {newRoundError && (
              <div className="p-2.5 rounded bg-rose-500/10 border border-rose-500/30 text-rose-700 dark:text-rose-300 text-xs">
                {newRoundError}
              </div>
            )}
            <form onSubmit={handleCreateRound} className="space-y-3">
              <div>
                <label className="block text-xs font-medium text-ink-secondary mb-1">Workspace</label>
                <select
                  value={newRoundWsId}
                  onChange={(e) => setNewRoundWsId(e.target.value)}
                  className="w-full px-3 py-2 text-xs bg-canvas border border-hairline rounded-lg text-ink"
                  required
                >
                  {workspaces.map((ws) => (
                    <option key={ws.id} value={ws.id}>
                      {ws.name} ({ws.id})
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <label className="block text-xs font-medium text-ink-secondary mb-1">Round Title</label>
                <input
                  type="text"
                  value={newRoundTitle}
                  onChange={(e) => setNewRoundTitle(e.target.value)}
                  placeholder="e.g., Round 2: Implementation & Demo"
                  className="w-full px-3 py-2 text-xs bg-canvas border border-hairline rounded-lg text-ink"
                  required
                />
              </div>
              <div className="grid grid-cols-2 gap-3">
                <div>
                  <label className="block text-xs font-medium text-ink-secondary mb-1">Max Marks</label>
                  <input
                    type="number"
                    min="1"
                    value={newRoundMaxScore}
                    onChange={(e) => setNewRoundMaxScore(e.target.value)}
                    className="w-full px-3 py-2 text-xs font-mono bg-canvas border border-hairline rounded-lg text-ink"
                    required
                  />
                </div>
                <div>
                  <label className="block text-xs font-medium text-ink-secondary mb-1">Due Date</label>
                  <input
                    type="date"
                    value={newRoundDueDate}
                    onChange={(e) => setNewRoundDueDate(e.target.value)}
                    className="w-full px-3 py-2 text-xs font-mono bg-canvas border border-hairline rounded-lg text-ink"
                    required
                  />
                </div>
              </div>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowNewRoundModal(false)}
                  className="px-3 py-1.5 text-xs text-ink-secondary hover:text-ink"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creatingRound}
                  className="px-4 py-1.5 text-xs font-semibold rounded-lg bg-[var(--accent-cta)] hover:bg-[var(--accent-cta-hover)] text-white dark:text-slate-950 disabled:opacity-50"
                >
                  {creatingRound ? 'Creating...' : 'Create Round'}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
};
