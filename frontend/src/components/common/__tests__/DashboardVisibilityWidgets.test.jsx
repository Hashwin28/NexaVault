import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import {
  DashboardDeadlinesWidget,
  DashboardNoticesWidget,
} from '../DashboardVisibilityWidgets';
import { workspaceApi } from '../../../api/workspaceApi';

describe('DashboardVisibilityWidgets', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('renders deadlines soonest-first with overdue distinction and click navigation', async () => {
    const onSelectDeadline = vi.fn();
    const onViewAll = vi.fn();

    vi.spyOn(workspaceApi, 'getDashboardDeadlines').mockResolvedValue({
      total_count: 2,
      items: [
        {
          round_id: 1,
          round_title: 'Architecture Review',
          order_index: 1,
          due_date: '2026-01-01T10:00:00Z',
          max_score: 50,
          is_open: true,
          is_overdue: true,
          workspace_id: 'WS-1',
          workspace_name: 'Software Engineering',
          project_id: 10,
          submission_status: null,
        },
        {
          round_id: 2,
          round_title: 'Final Demo',
          order_index: 2,
          due_date: '2099-05-01T10:00:00Z',
          max_score: 100,
          is_open: true,
          is_overdue: false,
          workspace_id: 'WS-2',
          workspace_name: 'DSA Lab',
          project_id: 11,
          submission_status: 'SUBMITTED',
        },
      ],
    });

    render(
      <DashboardDeadlinesWidget
        role="student"
        onSelectDeadline={onSelectDeadline}
        onViewAll={onViewAll}
      />
    );

    expect(screen.getByText(/Loading deadlines/i)).toBeInTheDocument();

    await waitFor(() => {
      expect(screen.getByText('Architecture Review')).toBeInTheDocument();
    });

    expect(screen.getByText('Overdue')).toBeInTheDocument();
    expect(screen.getByText(/Software Engineering/)).toBeInTheDocument();
    expect(screen.getByText('SUBMITTED')).toBeInTheDocument();

    fireEvent.click(screen.getByText('Architecture Review'));
    expect(onSelectDeadline).toHaveBeenCalledTimes(1);
    expect(onSelectDeadline.mock.calls[0][0].round_id).toBe(1);

    fireEvent.click(screen.getByRole('button', { name: /View all/i }));
    expect(onViewAll).toHaveBeenCalledTimes(1);
  });

  it('handles deadline widget empty and error states with Retry', async () => {
    const spy = vi
      .spyOn(workspaceApi, 'getDashboardDeadlines')
      .mockRejectedValueOnce(new Error('Network timeout'))
      .mockResolvedValueOnce({ total_count: 0, items: [] });

    render(<DashboardDeadlinesWidget role="staff" />);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Network timeout');
    });

    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));

    await waitFor(() => {
      expect(screen.getByText(/No open review-round deadlines right now/i)).toBeInTheDocument();
    });
    expect(spy).toHaveBeenCalledTimes(2);
  });

  it('renders notices with pinned badge, workspace name, expiry, and filters expired client-side', async () => {
    const onSelectNotice = vi.fn();

    vi.spyOn(workspaceApi, 'getDashboardNotices').mockResolvedValue({
      total_count: 2,
      items: [
        {
          id: 101,
          workspace_id: 'WS-1',
          workspace_name: 'Algorithms',
          title: 'Lab Room Changed',
          body: 'Move to Hall B',
          is_pinned: true,
          created_at: '2026-12-08T10:00:00Z',
          expires_at: '2099-12-09T10:00:00Z',
          author_name: 'Prof. Ada',
        },
        {
          id: 102,
          workspace_id: 'WS-1',
          workspace_name: 'Algorithms',
          title: 'Expired Notice',
          body: 'Should not render',
          is_pinned: false,
          created_at: '2020-01-01T10:00:00Z',
          expires_at: '2020-01-02T10:00:00Z',
          author_name: 'Prof. Ada',
        },
      ],
    });

    render(<DashboardNoticesWidget onSelectNotice={onSelectNotice} />);

    await waitFor(() => {
      expect(screen.getByText('Lab Room Changed')).toBeInTheDocument();
    });

    expect(screen.getByText('Pinned')).toBeInTheDocument();
    expect(screen.getByText(/Algorithms \(WS-1\)/)).toBeInTheDocument();
    expect(screen.getByText(/Expires/i)).toBeInTheDocument();
    expect(screen.queryByText('Expired Notice')).not.toBeInTheDocument();

    fireEvent.click(screen.getByText('Lab Room Changed'));
    expect(onSelectNotice).toHaveBeenCalledTimes(1);
    expect(onSelectNotice.mock.calls[0][0].id).toBe(101);
  });

  it('keeps notices widget independent when deadlines fails', async () => {
    vi.spyOn(workspaceApi, 'getDashboardDeadlines').mockRejectedValue(new Error('Deadlines down'));
    vi.spyOn(workspaceApi, 'getDashboardNotices').mockResolvedValue({
      total_count: 0,
      items: [],
    });

    render(
      <div>
        <DashboardDeadlinesWidget role="student" />
        <DashboardNoticesWidget />
      </div>
    );

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Deadlines down');
      expect(screen.getByText(/No active workspace notices right now/i)).toBeInTheDocument();
    });
  });
});
