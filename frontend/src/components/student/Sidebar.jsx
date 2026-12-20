import React from 'react';
import { 
  LayoutDashboard, 
  Layers, 
  Users, 
  FolderGit2, 
  UploadCloud, 
  CheckCircle2, 
  Search, 
  User, 
  LogOut,
  X
} from 'lucide-react';
import { NexaLogo } from '../layout/NexaLogo';
import { useAuth } from '../../context/AuthContext';

export const Sidebar = ({ activeTab, setActiveTab, isOpen, setIsOpen }) => {
  const { user, logout } = useAuth();

  const navItems = [
    { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
    { id: 'workspaces', label: 'Workspaces', icon: Layers },
    { id: 'groups', label: 'Groups', icon: Users },
    { id: 'projects', label: 'Projects', icon: FolderGit2 },
    { id: 'submissions', label: 'Submissions', icon: UploadCloud },
    { id: 'results', label: 'Results', icon: CheckCircle2 },
    { id: 'search', label: 'Smart Search', icon: Search },
  ];

  return (
    <>
      {/* Mobile Backdrop Overlay */}
      {isOpen && (
        <div 
          onClick={() => setIsOpen(false)}
          className="fixed inset-0 bg-black/60 z-40 lg:hidden"
        />
      )}

      {/* Sidebar Container */}
      <aside className={`
        fixed top-0 bottom-0 left-0 z-50 w-64 bg-sidebar border-r border-hairline
        flex flex-col justify-between transition-transform duration-200 select-none
        ${isOpen ? 'translate-x-0' : '-translate-x-full lg:translate-x-0'}
      `}>
        {/* Brand Header */}
        <div className="p-5 flex items-center justify-between border-b border-hairline">
          <div className="flex items-center gap-2">
            <NexaLogo size="sm" />
            <span className="text-[10px] font-mono font-semibold px-2 py-0.5 rounded bg-accent-subtle text-accent border border-accent-border uppercase tracking-wider">
              Student
            </span>
          </div>
          <button 
            onClick={() => setIsOpen(false)}
            className="lg:hidden text-ink-secondary hover:text-ink p-1 rounded"
            aria-label="Close navigation"
          >
            <X size={18} />
          </button>
        </div>

        {/* Navigation Section */}
        <div className="flex-1 overflow-y-auto p-3 space-y-1">
          <div className="px-3 py-1.5 text-[10px] font-semibold tracking-[0.06em] text-ink-muted uppercase">
            Menu
          </div>
          {navItems.map((item) => {
            const Icon = item.icon;
            const isActive = activeTab === item.id;
            return (
              <a
                key={item.id}
                href={`#${item.id}`}
                onClick={(e) => {
                  e.preventDefault();
                  setActiveTab(item.id);
                  if (window.innerWidth < 1024) setIsOpen(false);
                }}
                className={`
                  w-full flex items-center gap-3 px-3 py-2 rounded-md text-[13px] transition-colors outline-none cursor-pointer
                  ${isActive 
                    ? 'bg-accent-subtle text-accent font-semibold border border-accent-border' 
                    : 'text-ink-secondary hover:text-ink hover:bg-surface font-medium border border-transparent'}
                `}
              >
                <Icon size={15} className={isActive ? 'text-accent' : 'text-ink-muted'} />
                <span>{item.label}</span>
              </a>
            );
          })}
        </div>

        {/* Profile & Sign Out Footer */}
        <div className="p-3 border-t border-hairline bg-sidebar space-y-2">
          <div className="flex items-center gap-2.5 px-2.5 py-2 rounded-lg bg-surface border border-hairline">
            <div className="w-7 h-7 rounded-md bg-accent-subtle border border-accent-border flex items-center justify-center text-accent text-xs font-semibold">
              {user?.full_name ? user.full_name.charAt(0).toUpperCase() : 'S'}
            </div>
            <div className="flex-1 min-w-0">
              <p className="text-xs font-semibold text-ink truncate">
                {user?.full_name || 'Student Account'}
              </p>
              <p className="text-[10px] text-ink-muted truncate font-mono">
                {user?.email}
              </p>
            </div>
          </div>

          <div className="flex items-center gap-2">
            <button
              onClick={() => {
                setActiveTab('profile');
                if (window.innerWidth < 1024) setIsOpen(false);
              }}
              className="flex-1 flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-md text-xs font-medium text-ink-secondary bg-surface border border-hairline hover:text-ink hover:border-ink-muted transition-colors"
            >
              <User size={12} className="text-ink-muted" />
              <span>Profile</span>
            </button>
            <button
              onClick={logout}
              className="flex items-center justify-center gap-1.5 px-2.5 py-1.5 rounded-md text-xs font-medium text-rose-600 dark:text-rose-400 bg-rose-500/10 border border-rose-500/25 hover:bg-rose-500/15 transition-colors"
              title="Sign Out"
            >
              <LogOut size={12} />
              <span>Exit</span>
            </button>
          </div>
        </div>
      </aside>
    </>
  );
};

export default Sidebar;
