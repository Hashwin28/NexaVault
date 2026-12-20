import React from 'react';
import { Menu } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { ThemeToggle } from '../ui/ThemeToggle';

export const Header = ({ onOpenSidebar, activeTab }) => {
  const { user } = useAuth();

  const tabTitles = {
    dashboard: 'Student Dashboard',
    workspaces: 'Workspaces',
    groups: 'Group Vault',
    projects: 'Projects',
    submissions: 'Submissions & Updates',
    results: 'Results & Evaluation',
    search: 'Smart Search',
    profile: 'Student Profile',
  };

  const title = tabTitles[activeTab] || 'Student Portal';

  return (
    <header className="sticky top-0 z-30 w-full bg-sidebar/95 backdrop-blur-sm border-b border-hairline px-6 py-3.5 flex items-center justify-between select-none">
      {/* Left: Mobile Toggle & Page Title */}
      <div className="flex items-center gap-4">
        <button
          onClick={onOpenSidebar}
          className="lg:hidden text-ink-secondary hover:text-ink p-1.5 rounded-md bg-surface border border-hairline"
          aria-label="Open navigation menu"
        >
          <Menu size={18} />
        </button>

        <div>
          <div className="flex items-center gap-2">
            <h1 className="text-base sm:text-lg font-semibold tracking-tight text-ink font-sans">
              {title}
            </h1>
            <span className="hidden sm:inline-flex items-center gap-1.5 px-2 py-0.5 rounded bg-accent-subtle border border-accent-border text-[10px] font-mono font-semibold text-accent uppercase tracking-wider">
              Student
            </span>
          </div>
          <p className="text-xs text-ink-muted hidden sm:block">
            NexaVault Academic Management Platform
          </p>
        </div>
      </div>

      {/* Right: Theme Toggle & Status Badges */}
      <div className="flex items-center gap-2.5">
        <ThemeToggle />
        <div className="hidden sm:flex items-center gap-2 px-3 py-1 rounded-lg bg-surface border border-hairline text-xs text-ink-secondary">
          <span className="w-1.5 h-1.5 rounded-full bg-accent"></span>
          <span className="text-accent font-mono font-medium">STUDENT</span>
          <span className="text-ink-muted">|</span>
          <span className="truncate max-w-[180px] text-ink font-medium">{user?.full_name || user?.email}</span>
        </div>
      </div>
    </header>
  );
};

export default Header;
