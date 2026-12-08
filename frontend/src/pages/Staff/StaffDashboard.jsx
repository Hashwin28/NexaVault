import React, { useState, useEffect, lazy, Suspense } from 'react';
import { StaffSidebar } from '../../components/staff/StaffSidebar';
import { StaffHeader } from '../../components/staff/StaffHeader';
import { TabLoadingFallback } from '../../components/common/TabLoadingFallback';

const StaffDashboardView = lazy(() => import('./StaffDashboardView').then(m => ({ default: m.StaffDashboardView })));
const StaffWorkspacesView = lazy(() => import('./StaffWorkspacesView').then(m => ({ default: m.StaffWorkspacesView })));
const StaffGroupsView = lazy(() => import('./StaffGroupsView').then(m => ({ default: m.StaffGroupsView })));
const StaffProjectsView = lazy(() => import('./StaffProjectsView').then(m => ({ default: m.StaffProjectsView })));
const StaffReviewQueueView = lazy(() => import('./StaffReviewQueueView').then(m => ({ default: m.StaffReviewQueueView })));
const StaffSmartSearchView = lazy(() => import('./StaffSmartSearchView').then(m => ({ default: m.StaffSmartSearchView })));
const StaffAuditTrailView = lazy(() => import('./StaffAuditTrailView').then(m => ({ default: m.StaffAuditTrailView })));
const StaffProfileView = lazy(() => import('./StaffProfileView').then(m => ({ default: m.StaffProfileView })));
const StaffProjectDetailView = lazy(() => import('./StaffProjectDetailView').then(m => ({ default: m.StaffProjectDetailView })));
const StaffResultsView = lazy(() => import('./StaffResultsView').then(m => ({ default: m.StaffResultsView })));

const VALID_STAFF_TABS = [
  'dashboard',
  'workspaces',
  'groups',
  'projects',
  'review-queue',
  'results',
  'search',
  'audit',
  'profile',
  'project-detail',
];

const parseStaffUrlHash = () => {
  if (typeof window === 'undefined') return { tab: 'dashboard', workspaceId: null, projectId: null, section: null };
  const rawHash = window.location.hash.replace(/^#\/?/, '');
  const [routePart, queryPart] = rawHash.split('?');
  const searchParams = new URLSearchParams(queryPart || '');

  const segments = (routePart || '').split('/').filter(Boolean);
  const primaryTab = segments[0] || 'dashboard';
  const tab = VALID_STAFF_TABS.includes(primaryTab) ? primaryTab : 'dashboard';

  let workspaceId = searchParams.get('workspaceId') || searchParams.get('workspace') || null;
  let projectId = searchParams.get('projectId') || searchParams.get('project') || null;
  let section = searchParams.get('section') || searchParams.get('tab') || null;

  if (tab === 'project-detail') {
    if (!projectId && segments[1] && /^\d+$/.test(segments[1])) {
      projectId = segments[1];
    }
    if (!section && segments[2]) {
      section = segments[2];
    }
  }

  return { tab, workspaceId, projectId, section };
};

export const StaffDashboard = () => {
  const initial = parseStaffUrlHash();
  const [activeTab, setActiveTabState] = useState(initial.tab);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState(initial.workspaceId);
  const [selectedWorkspaceSubTab, setSelectedWorkspaceSubTab] = useState(initial.section);
  const [selectedProjectId, setSelectedProjectId] = useState(initial.projectId);
  const [selectedSection, setSelectedSection] = useState(initial.section);
  const [visitedTabs, setVisitedTabs] = useState(() => new Set([initial.tab]));

  const setActiveTab = (tab, params = {}) => {
    if (!VALID_STAFF_TABS.includes(tab)) return;
    setActiveTabState(tab);
    setVisitedTabs((prev) => new Set([...prev, tab]));
    const searchParams = new URLSearchParams();
    if (params.workspaceId) searchParams.set('workspaceId', params.workspaceId);
    if (params.projectId) searchParams.set('projectId', params.projectId);
    if (params.section) searchParams.set('section', params.section);
    const queryString = searchParams.toString();
    window.location.hash = queryString ? `#${tab}?${queryString}` : `#${tab}`;
  };

  useEffect(() => {
    const handleHashChange = () => {
      const { tab, workspaceId, projectId, section } = parseStaffUrlHash();
      setActiveTabState(tab);
      setVisitedTabs((prev) => new Set([...prev, tab]));
      if (workspaceId) setSelectedWorkspaceId(workspaceId);
      if (projectId) setSelectedProjectId(projectId);
      if (section) setSelectedSection(section);
    };

    if (!window.location.hash) {
      window.location.hash = '#dashboard';
    } else {
      handleHashChange();
    }

    window.addEventListener('hashchange', handleHashChange);
    return () => window.removeEventListener('hashchange', handleHashChange);
  }, []);

  const handleNavigate = (tab, target = null) => {
    if (target && typeof target === 'object') {
      const { workspaceId, subTab } = target;
      if (workspaceId) setSelectedWorkspaceId(workspaceId);
      if (subTab) setSelectedWorkspaceSubTab(subTab);
      setActiveTab(tab, {
        ...(workspaceId ? { workspaceId } : {}),
        ...(subTab ? { section: subTab } : {}),
      });
    } else if (target) {
      setSelectedWorkspaceId(target);
      setSelectedWorkspaceSubTab(null);
      setActiveTab(tab, { workspaceId: target });
    } else {
      setActiveTab(tab);
    }
  };

  const handleSelectProject = (projectId, section = null) => {
    setSelectedProjectId(projectId);
    setSelectedSection(section || null);
    setActiveTab('project-detail', { projectId, ...(section ? { section } : {}) });
  };

  return (
    <div className="min-h-screen bg-[#080C0E] text-[#ECF1F4] flex font-sans select-none">
      {/* Staff Sidebar */}
      <StaffSidebar
        activeTab={activeTab}
        setActiveTab={setActiveTab}
        isOpen={sidebarOpen}
        setIsOpen={setSidebarOpen}
      />

      {/* Main Content Area */}
      <div className="flex-1 lg:pl-64 flex flex-col min-w-0 min-h-screen">
        {/* Staff Header */}
        <StaffHeader
          activeTab={activeTab}
          onOpenSidebar={() => setSidebarOpen(true)}
        />

        {/* Dynamic Staff View with Keep-Alive & Lazy Loading */}
        <main className="flex-1 p-6 lg:p-8 space-y-8 max-w-7xl w-full mx-auto">
          <Suspense fallback={<TabLoadingFallback message="Loading oversight module..." />}>
            {visitedTabs.has('dashboard') && (
              <div className={activeTab === 'dashboard' ? 'block' : 'hidden'}>
                <StaffDashboardView onNavigate={handleNavigate} />
              </div>
            )}

            {visitedTabs.has('workspaces') && (
              <div className={activeTab === 'workspaces' ? 'block' : 'hidden'}>
                <StaffWorkspacesView
                  selectedWorkspaceId={selectedWorkspaceId}
                  initialSubTab={selectedWorkspaceSubTab}
                  onSelectProject={handleSelectProject}
                />
              </div>
            )}

            {visitedTabs.has('groups') && (
              <div className={activeTab === 'groups' ? 'block' : 'hidden'}>
                <StaffGroupsView
                  onSelectProject={handleSelectProject}
                />
              </div>
            )}

            {visitedTabs.has('projects') && (
              <div className={activeTab === 'projects' ? 'block' : 'hidden'}>
                <StaffProjectsView
                  onSelectProject={handleSelectProject}
                />
              </div>
            )}

            {visitedTabs.has('review-queue') && (
              <div className={activeTab === 'review-queue' ? 'block' : 'hidden'}>
                <StaffReviewQueueView />
              </div>
            )}

            {visitedTabs.has('results') && (
              <div className={activeTab === 'results' ? 'block' : 'hidden'}>
                <StaffResultsView selectedWorkspaceId={selectedWorkspaceId} />
              </div>
            )}

            {visitedTabs.has('search') && (
              <div className={activeTab === 'search' ? 'block' : 'hidden'}>
                <StaffSmartSearchView onSelectProject={handleSelectProject} />
              </div>
            )}

            {visitedTabs.has('audit') && (
              <div className={activeTab === 'audit' ? 'block' : 'hidden'}>
                <StaffAuditTrailView />
              </div>
            )}

            {visitedTabs.has('profile') && (
              <div className={activeTab === 'profile' ? 'block' : 'hidden'}>
                <StaffProfileView />
              </div>
            )}

            {visitedTabs.has('project-detail') && (
              <div className={activeTab === 'project-detail' ? 'block' : 'hidden'}>
                <StaffProjectDetailView
                  projectId={selectedProjectId}
                  initialSection={selectedSection}
                  onBack={() => setActiveTab('projects')}
                />
              </div>
            )}
          </Suspense>
        </main>

        {/* Global Staff Footer */}
        <footer className="p-6 border-t border-[#1B262E] text-center text-xs font-mono text-slate-500 flex flex-col sm:flex-row justify-between items-center max-w-7xl w-full mx-auto gap-2">
          <p>© 2026 NexaVault Academic Engine. Staff Oversight Portal.</p>
          <div className="flex items-center gap-4">
            <span className="text-teal-400">● Role: Staff / Oversight</span>
            <span>•</span>
            <span className="text-emerald-400">API Connection: PostgreSQL Active</span>
          </div>
        </footer>
      </div>
    </div>
  );
};


export default StaffDashboard;
