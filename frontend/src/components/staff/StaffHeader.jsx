import React from 'react';
import { Menu } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { ThemeToggle } from '../ui/ThemeToggle';

export const StaffHeader = ({ activeTab, onOpenSidebar }) => {
  const { user } = useAuth();

  const titleMap = {
    dashboard: 'Staff Overview & Dashboard',
    workspaces: 'Managed Workspaces',
    groups: 'Project Groups',
    projects: 'Project Repository',
    'review-queue': 'Submission Review Queue',
    results: 'Results & Marks',
    search: 'Smart Search Engine',
    audit: 'Workspace Audit Logs',
    profile: 'Staff Profile & Security',
    'project-detail': 'Project Oversight & Evaluation',
  };

  return (
    <header className="sticky top-0 z-30 bg-sidebar/95 backdrop-blur-sm border-b border-hairline px-6 py-3.5 flex items-center justify-between select-none">
      <div className="flex items-center gap-4">
        <button
          onClick={onOpenSidebar}
          className="p-1.5 text-ink-secondary hover:text-ink lg:hidden rounded-md bg-surface border border-hairline"
          aria-label="Open sidebar"
        >
          <Menu size={18} />
        </button>

        <div>
          <h1 className="text-base sm:text-lg font-semibold text-ink tracking-tight font-sans">
            {titleMap[activeTab] || 'Staff Portal'}
          </h1>
          <p className="text-xs text-ink-muted">
            NexaVault Academic Management Platform
          </p>
        </div>
      </div>

      <div className="flex items-center gap-2.5">
        <ThemeToggle />
        <div className="hidden sm:flex items-center gap-2 px-3 py-1 rounded-lg bg-surface border border-hairline text-xs text-ink-secondary">
          <span className="w-1.5 h-1.5 rounded-full bg-accent"></span>
          <span className="text-accent font-mono font-medium">STAFF</span>
          <span className="text-ink-muted">|</span>
          <span className="truncate max-w-[180px] text-ink font-medium">{user?.full_name || user?.email}</span>
        </div>
      </div>
    </header>
  );
};

export default StaffHeader;
