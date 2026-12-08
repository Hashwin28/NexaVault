import React, { useState, useEffect, lazy, Suspense } from 'react';
import { Sidebar } from '../../components/student/Sidebar';
import { Header } from '../../components/student/Header';
import { TabLoadingFallback } from '../../components/common/TabLoadingFallback';

const DashboardView = lazy(() => import('./DashboardView').then(m => ({ default: m.DashboardView })));
const WorkspacesView = lazy(() => import('./WorkspacesView').then(m => ({ default: m.WorkspacesView })));
const GroupsView = lazy(() => import('./GroupsView').then(m => ({ default: m.GroupsView })));
const ProjectsView = lazy(() => import('./ProjectsView').then(m => ({ default: m.ProjectsView })));
const SubmissionsView = lazy(() => import('./SubmissionsView').then(m => ({ default: m.SubmissionsView })));
const ResultsView = lazy(() => import('./ResultsView').then(m => ({ default: m.ResultsView })));
const SmartSearchView = lazy(() => import('./SmartSearchView').then(m => ({ default: m.SmartSearchView })));
const ProfileView = lazy(() => import('./ProfileView').then(m => ({ default: m.ProfileView })));

const VALID_TABS = ['dashboard', 'workspaces', 'groups', 'projects', 'submissions', 'results', 'search', 'profile'];

const parseUrlHash = () => {
  if (typeof window === 'undefined') return { tab: 'dashboard', projectId: null, section: null, workspaceId: null, roundId: null };
  const rawHash = window.location.hash.replace(/^#\/?/, '');
  const [routePart, queryPart] = rawHash.split('?');
  const searchParams = new URLSearchParams(queryPart || '');

  // Support path routing like #projects/188/submissions as well as #projects?projectId=188&section=submissions
  const segments = (routePart || '').split('/').filter(Boolean);
  const primaryTab = segments[0] || 'dashboard';
  const tab = VALID_TABS.includes(primaryTab) ? primaryTab : 'dashboard';

  let projectId = searchParams.get('projectId') || searchParams.get('project') || null;
  let section = searchParams.get('section') || searchParams.get('tab') || null;
  const workspaceId = searchParams.get('workspaceId') || searchParams.get('workspace') || null;
  const roundId = searchParams.get('roundId') || searchParams.get('round') || null;

  if (tab === 'projects') {
    if (!projectId && segments[1] && /^\d+$/.test(segments[1])) {
      projectId = segments[1];
    }
    if (!section && segments[2]) {
      section = segments[2];
    }
  }

  return { tab, projectId, section, workspaceId, roundId };
};

export const StudentDashboard = () => {
  const initial = parseUrlHash();
  const [activeTab, setActiveTabState] = useState(initial.tab);
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [selectedProjectId, setSelectedProjectId] = useState(initial.projectId);
  const [selectedSection, setSelectedSection] = useState(initial.section);
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState(initial.workspaceId);
  const [selectedRoundId, setSelectedRoundId] = useState(initial.roundId);
  const [visitedTabs, setVisitedTabs] = useState(() => new Set([initial.tab]));

  const setActiveTab = (tab, projectIdOrOpts = null, section = null) => {
    if (!VALID_TABS.includes(tab)) return;
    setActiveTabState(tab);
    setVisitedTabs(prev => new Set([...prev, tab]));

    const opts = projectIdOrOpts && typeof projectIdOrOpts === 'object'
      ? projectIdOrOpts
      : { projectId: projectIdOrOpts, section };

    if (opts.workspaceId !== undefined) {
      setSelectedWorkspaceId(opts.workspaceId);
    }
    if (opts.roundId !== undefined) {
      setSelectedRoundId(opts.roundId);
    }

    if (tab === 'projects') {
      if (opts.projectId) setSelectedProjectId(opts.projectId);
      if (opts.section) setSelectedSection(opts.section);
      const pid = opts.projectId || selectedProjectId;
      if (pid) {
        window.location.hash = opts.section ? `#projects?projectId=${pid}&section=${opts.section}` : `#projects?projectId=${pid}`;
        return;
      }
    }

    const params = new URLSearchParams();
    if (opts.workspaceId) params.set('workspaceId', opts.workspaceId);
    if (opts.roundId) params.set('roundId', opts.roundId);
    const qs = params.toString();
    window.location.hash = qs ? `#${tab}?${qs}` : `#${tab}`;
  };

  useEffect(() => {
    const handleHashChange = () => {
      const { tab, projectId, section, workspaceId, roundId } = parseUrlHash();
      setActiveTabState(tab);
      setVisitedTabs(prev => new Set([...prev, tab]));
      if (projectId) setSelectedProjectId(projectId);
      if (section) setSelectedSection(section);
      if (workspaceId) setSelectedWorkspaceId(workspaceId);
      if (roundId) setSelectedRoundId(roundId);
    };

    if (!window.location.hash) {
      window.location.hash = '#dashboard';
    } else {
      handleHashChange();
    }

    window.addEventListener('hashchange', handleHashChange);
    return () => window.removeEventListener('hashchange', handleHashChange);
  }, []);

  return (
    <div className="min-h-screen bg-vault-canvas text-vault-text flex font-sans select-none">
      {/* Sidebar */}
      <Sidebar 
        activeTab={activeTab} 
        setActiveTab={setActiveTab} 
        isOpen={sidebarOpen} 
        setIsOpen={setSidebarOpen} 
      />

      {/* Main Container */}
      <div className="flex-1 lg:pl-64 flex flex-col min-w-0 min-h-screen">
        {/* Top Header */}
        <Header 
          activeTab={activeTab} 
          onOpenSidebar={() => setSidebarOpen(true)} 
        />

        {/* Dynamic Content Views with Keep-Alive / Lazy-Hydration */}
        <main className="flex-1 p-6 lg:p-8 space-y-8 max-w-7xl w-full mx-auto">
          <Suspense fallback={<TabLoadingFallback message="Loading view..." />}>
            {visitedTabs.has('dashboard') && (
              <div className={activeTab === 'dashboard' ? 'block' : 'hidden'}>
                <DashboardView onNavigate={(tab, projId, sec) => setActiveTab(tab, projId, sec)} />
              </div>
            )}

            {visitedTabs.has('workspaces') && (
              <div className={activeTab === 'workspaces' ? 'block' : 'hidden'}>
                <WorkspacesView
                  selectedWorkspaceId={selectedWorkspaceId}
                  onSelectProject={(projId) => setActiveTab('projects', projId)}
                  onNavigate={(tab, projId, sec) => setActiveTab(tab, projId, sec)}
                />
              </div>
            )}

            {visitedTabs.has('groups') && (
              <div className={activeTab === 'groups' ? 'block' : 'hidden'}>
                <GroupsView onNavigate={(tab, projId, sec) => setActiveTab(tab, projId, sec)} />
              </div>
            )}

            {visitedTabs.has('projects') && (
              <div className={activeTab === 'projects' ? 'block' : 'hidden'}>
                <ProjectsView 
                  defaultProjectId={selectedProjectId}
                  initialSection={selectedSection}
                  onNavigate={(tab, projId, sec) => setActiveTab(tab, projId, sec)} 
                />
              </div>
            )}

            {visitedTabs.has('submissions') && (
              <div className={activeTab === 'submissions' ? 'block' : 'hidden'}>
                <SubmissionsView
                  initialWorkspaceId={selectedWorkspaceId}
                  initialRoundId={selectedRoundId}
                />
              </div>
            )}

            {visitedTabs.has('results') && (
              <div className={activeTab === 'results' ? 'block' : 'hidden'}>
                <ResultsView />
              </div>
            )}

            {visitedTabs.has('search') && (
              <div className={activeTab === 'search' ? 'block' : 'hidden'}>
                <SmartSearchView />
              </div>
            )}

            {visitedTabs.has('profile') && (
              <div className={activeTab === 'profile' ? 'block' : 'hidden'}>
                <ProfileView />
              </div>
            )}
          </Suspense>
        </main>

        {/* Global Footer */}
        <footer className="p-6 border-t border-vault-border/30 text-center text-xs font-mono text-slate-600 flex flex-col sm:flex-row justify-between items-center max-w-7xl w-full mx-auto gap-2">
          <p>© 2026 NexaVault Platform. Academic Workspace & Submission Lifecycle Engine.</p>
          <div className="flex items-center gap-4">
            <span className="text-teal-500/80">● Active Node: NV-NODE-01</span>
            <span>•</span>
            <span className="text-slate-400">PostgreSQL Connection: Verified</span>
          </div>
        </footer>

      </div>
    </div>
  );
};


export default StudentDashboard;
