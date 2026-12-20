import React from 'react';
import { render, screen, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { App } from '../../../App';
import { authApi } from '../../../api/authApi';
import { useAuth } from '../../../context/AuthContext';

vi.mock('../../../api/authApi', () => ({
  authApi: {
    prewarm: vi.fn(),
    login: vi.fn(),
    register: vi.fn(),
    getMe: vi.fn(),
  },
}));

vi.mock('../../Student/StudentDashboard', () => ({
  StudentDashboard: () => <div data-testid="student-dashboard">Student Dashboard</div>,
  default: () => <div data-testid="student-dashboard">Student Dashboard</div>,
}));

vi.mock('../../Staff/StaffDashboard', () => ({
  StaffDashboard: () => <div data-testid="staff-dashboard">Staff Dashboard</div>,
  default: () => <div data-testid="staff-dashboard">Staff Dashboard</div>,
}));

vi.mock('../../Admin/AdminDashboard', () => ({
  AdminDashboard: () => <div data-testid="admin-dashboard">Admin Dashboard</div>,
  default: () => <div data-testid="admin-dashboard">Admin Dashboard</div>,
}));

describe('Global Building Mode', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.stubEnv('VITE_BUILDING_MODE', 'true');
    localStorage.clear();
    window.history.replaceState(null, '', '/');
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('renders the Building Page by default and hides login/registration', async () => {
    render(<App />);

    expect(
      await screen.findByRole('heading', { name: /Something Significant\s*Is Taking Shape\./i })
    ).toBeInTheDocument();
    expect(screen.getByText(/CURRENTLY IN DEVELOPMENT/i)).toBeInTheDocument();
    expect(
      screen.getByText(/NexaVault is being engineered to bring teams, projects, collaboration, and academic workflows into one unified workspace\./i)
    ).toBeInTheDocument();
    expect(screen.getByRole('status', { name: /Application status: Building/i })).toHaveTextContent('BUILDING');
    expect(screen.queryByLabelText(/University Email/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Sign In/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Register an account/i })).not.toBeInTheDocument();
  });

  it('blocks saved JWT sessions and redirects protected routes to the Building Page', async () => {
    localStorage.setItem('nexavault_jwt_token', 'existing-valid-jwt');
    window.history.replaceState(null, '', '/workspaces#admin');
    authApi.getMe.mockResolvedValue({
      id: 4023,
      email: 'admin@nexavault.edu',
      full_name: 'System Administrator',
      role: 'administrator',
      is_active: true,
    });

    render(<App />);

    expect(
      await screen.findByRole('heading', { name: /Something Significant\s*Is Taking Shape\./i })
    ).toBeInTheDocument();
    await waitFor(() => {
      expect(window.location.pathname).toBe('/');
      expect(window.location.hash).toBe('');
    });

    expect(authApi.getMe).not.toHaveBeenCalled();
    expect(screen.queryByTestId('admin-dashboard')).not.toBeInTheDocument();
    expect(screen.queryByTestId('staff-dashboard')).not.toBeInTheDocument();
    expect(screen.queryByTestId('student-dashboard')).not.toBeInTheDocument();
  });

  it('rejects direct login and register calls while Building Mode is active', async () => {
    let authRef;
    const AuthProbe = () => {
      authRef = useAuth();
      return null;
    };

    const { AuthProvider } = await import('../../../context/AuthContext');
    render(
      <AuthProvider>
        <AuthProbe />
      </AuthProvider>
    );

    await expect(authRef.login('aid25064@nexavault.edu', 'aid25064')).rejects.toThrow(/Building Mode/i);
    await expect(authRef.register('new@nexavault.edu', 'Password123!', 'New User')).rejects.toThrow(/Building Mode/i);
    expect(authApi.login).not.toHaveBeenCalled();
    expect(authApi.register).not.toHaveBeenCalled();
    expect(authRef.isAuthenticated).toBe(false);
  });
});
