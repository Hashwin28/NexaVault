import React from 'react';
import { Menu } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { ThemeToggle } from '../ui/ThemeToggle';

export const AdminHeader = ({ activeTab, onOpenSidebar }) => {
  const { user } = useAuth();

  const titleMap = {
    dashboard: 'Department Overview',
    workspaces: 'Workspace Management',
    projects: 'Project Monitoring',
    staff: 'Staff Management',
    students: 'Student Management',
    audit: 'Audit Trail',
    reports: 'Reports & Analytics',
    profile: 'My Profile',
  };

  return (
    <header className="sticky top-0 z-30 bg-[#0B0F12] border-b border-[#1B262E] px-6 py-3.5 flex items-center justify-between select-none">
      <div className="flex items-center gap-4">
        <button
          onClick={onOpenSidebar}
          className="p-1.5 text-slate-400 hover:text-slate-200 lg:hidden rounded bg-[#11181C] border border-[#1B262E]"
          aria-label="Open sidebar"
        >
          <Menu size={18} />
        </button>

        <div>
          <h1 className="text-lg font-semibold text-slate-100 tracking-tight font-sans">
            {titleMap[activeTab] || 'Administrator Console'}
          </h1>
          <p className="text-[11px] text-slate-400">
            NexaVault Academic Governance & Oversight
          </p>
        </div>
      </div>

      <div className="flex items-center gap-2.5">
        <ThemeToggle />
        <div className="hidden sm:flex items-center gap-2 px-3 py-1 rounded-lg bg-surface border border-hairline text-xs text-ink-secondary">
          <span className="w-1.5 h-1.5 rounded-full bg-amber-500"></span>
          <span className="text-amber-600 dark:text-amber-400 font-mono font-medium">ADMIN</span>
          <span className="text-ink-muted">|</span>
          <span className="truncate max-w-[180px] text-ink">{user?.full_name || user?.email}</span>
        </div>
      </div>
    </header>
  );
};

export default AdminHeader;
