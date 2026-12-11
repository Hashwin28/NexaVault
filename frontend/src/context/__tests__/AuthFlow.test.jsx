import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { App } from '../../App';
import { authApi } from '../../api/authApi';

vi.mock('../../api/authApi', () => ({
  authApi: {
    prewarm: vi.fn().mockResolvedValue({ server: 'online', database: 'active' }),
    login: vi.fn(),
    register: vi.fn(),
    getMe: vi.fn(),
  },
}));

vi.mock('../../pages/Student/StudentDashboard', () => ({
  StudentDashboard: () => <div data-testid="student-dashboard">Student Dashboard</div>,
  default: () => <div data-testid="student-dashboard">Student Dashboard</div>,
}));

vi.mock('../../pages/Staff/StaffDashboard', () => ({
  StaffDashboard: () => <div data-testid="staff-dashboard">Staff Dashboard</div>,
  default: () => <div data-testid="staff-dashboard">Staff Dashboard</div>,
}));

vi.mock('../../pages/Admin/AdminDashboard', () => ({
  AdminDashboard: () => <div data-testid="admin-dashboard">Admin Dashboard</div>,
  default: () => <div data-testid="admin-dashboard">Admin Dashboard</div>,
}));

describe('NexaVault Authentication & Role Routing Flow', () => {
  beforeEach(() => {
    vi.stubEnv('VITE_BUILDING_MODE', 'false');
    vi.clearAllMocks();
    localStorage.clear();
    window.location.hash = '';
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('displays error alert and preserves email when login fails with invalid credentials', async () => {
    const err = new Error('The email or password you entered is incorrect. Please try again.');
    err.status = 401;
    authApi.login.mockRejectedValueOnce(err);

    render(<App />);

    const emailInput = await screen.findByLabelText(/University Email/i);
    const passwordInput = screen.getByLabelText(/^Password/i);

    fireEvent.change(emailInput, { target: { value: 'aid25064@nexavault.edu' } });
    fireEvent.change(passwordInput, { target: { value: 'wrongpassword' } });
    fireEvent.click(screen.getByRole('button', { name: /Sign In/i }));

    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent(/Invalid Credentials/i);
    expect(alert).toHaveTextContent(/incorrect/i);
    expect(screen.getByLabelText(/University Email/i)).toHaveValue('aid25064@nexavault.edu');
    expect(localStorage.getItem('nexavault_jwt_token')).toBeNull();
  });

  it.each([
    ['student', 'aid25064@nexavault.edu', 'aid25064', 'student-dashboard'],
    ['staff', 'ps_ardra@nexavault.edu', 'ps_ardra', 'staff-dashboard'],
    ['administrator', 'admin@nexavault.edu', 'AdminVault2026!', 'admin-dashboard'],
  ])('logs in %s and routes to %s', async (role, email, password, expectedTestId) => {
    authApi.login.mockResolvedValueOnce({
      access_token: `jwt-${role}`,
      token_type: 'bearer',
      user: { id: 1, email, full_name: email.split('@')[0], role, is_active: true },
    });

    render(<App />);

    const emailInput = await screen.findByLabelText(/University Email/i);
    const passwordInput = screen.getByLabelText(/^Password/i);

    fireEvent.change(emailInput, { target: { value: `  ${email}  ` } });
    fireEvent.change(passwordInput, { target: { value: password } });
    fireEvent.click(screen.getByRole('button', { name: /Sign In/i }));

    await waitFor(() => {
      expect(screen.getByTestId(expectedTestId)).toBeInTheDocument();
    });
    expect(authApi.login).toHaveBeenCalledWith(email, password);
    expect(localStorage.getItem('nexavault_jwt_token')).toBe(`jwt-${role}`);
  });

  it('persists authenticated session across page refresh when token is valid', async () => {
    localStorage.setItem('nexavault_jwt_token', 'valid-token');
    authApi.getMe.mockResolvedValueOnce({
      id: 5197,
      email: 'aid25064@nexavault.edu',
      full_name: 'aid25064',
      role: 'student',
      is_active: true,
    });

    render(<App />);

    await waitFor(() => {
      expect(screen.getByTestId('student-dashboard')).toBeInTheDocument();
    });
    expect(authApi.getMe).toHaveBeenCalledWith('valid-token');
  });

  it('clears stored token on 401 during session verification', async () => {
    localStorage.setItem('nexavault_jwt_token', 'expired-token');
    const err = new Error('Could not validate authentication credentials');
    err.status = 401;
    authApi.getMe.mockRejectedValueOnce(err);

    render(<App />);

    await waitFor(() => {
      expect(screen.getByLabelText(/University Email/i)).toBeInTheDocument();
    });
    expect(localStorage.getItem('nexavault_jwt_token')).toBeNull();
  });

  it('retains stored token on transient 503 error during session verification', async () => {
    localStorage.setItem('nexavault_jwt_token', 'valid-token');
    const err = new Error('Server unavailable');
    err.status = 503;
    authApi.getMe.mockRejectedValueOnce(err);

    render(<App />);

    await waitFor(() => {
      expect(screen.getByLabelText(/University Email/i)).toBeInTheDocument();
    });
    expect(localStorage.getItem('nexavault_jwt_token')).toBe('valid-token');
  });
});
