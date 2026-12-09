import React from 'react';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { vi, describe, it, expect, beforeEach } from 'vitest';
import { DepartmentHealthSection } from '../DepartmentHealthSection';
import { adminApi } from '../../../api/adminApi';

vi.mock('../../../api/adminApi', () => ({
  adminApi: {
    getDepartmentHealth: vi.fn(),
  },
}));

const sampleHealth = {
  department: 'CS',
  thresholds: { delayed_evaluation_days: 3, inactivity_threshold_days: 7 },
  review_queue_ageing: {
    buckets: [
      { label: '0-2 days', count: 1 },
      { label: '3-7 days', count: 2 },
      { label: '8+ days', count: 1 },
    ],
    total_pending: 4,
    delayed_evaluations_count: 3,
  },
  teams_at_risk: {
    total_at_risk: 1,
    items: [
      {
        project_id: 12,
        project_name: 'Proj Beta',
        workspace_id: 'WS-CS-1',
        workspace_name: 'Distributed Systems',
        reasons: ['Missed 1 open round deadline(s)', 'Inactive for 10 days'],
        inactivity_days: 10,
        missed_deadlines_count: 1,
      },
    ],
  },
  workspace_evaluation_progress: [
    {
      workspace_id: 'WS-CS-1',
      workspace_name: 'Distributed Systems',
      projects_count: 2,
      rounds_count: 2,
      expected_submissions: 4,
      submitted_count: 3,
      evaluated_count: 1,
      published_count: 1,
      completion_percentage: 25.0,
    },
  ],
  submission_statistics: {
    total_submissions: 4,
    pending_review: 2,
    in_review: 1,
    evaluated: 1,
    published: 1,
    publication_rate_pct: 100.0,
  },
  needs_attention: [
    {
      severity: 'high',
      title: '3 delayed evaluation(s)',
      detail: 'Pending submissions waiting >= 3 days for staff review.',
      target_view: 'reports',
      workspace_id: null,
    },
  ],
};

describe('DepartmentHealthSection', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('shows loading state and renders department health metrics with needs-attention navigation', async () => {
    let resolveFn;
    adminApi.getDepartmentHealth.mockImplementation(
      () =>
        new Promise((resolve) => {
          resolveFn = resolve;
        })
    );
    const onNavigate = vi.fn();

    render(<DepartmentHealthSection onNavigate={onNavigate} />);
    expect(screen.getByText(/Loading department health metrics/i)).toBeInTheDocument();

    resolveFn(sampleHealth);

    await waitFor(() => {
      expect(screen.getByText('3 delayed evaluation(s)')).toBeInTheDocument();
    });

    expect(screen.getByText('0-2 days')).toBeInTheDocument();
    expect(screen.getByText('3-7 days')).toBeInTheDocument();
    expect(screen.getByText('8+ days')).toBeInTheDocument();
    expect(screen.getByText('Proj Beta')).toBeInTheDocument();
    expect(screen.getByText('Distributed Systems')).toBeInTheDocument();
    expect(screen.getByText(/\(25%\)/)).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /3 delayed evaluation\(s\)/i }));
    expect(onNavigate).toHaveBeenCalledWith('reports');
  });

  it('renders clean empty states when department has no bottlenecks or workspaces', async () => {
    adminApi.getDepartmentHealth.mockResolvedValue({
      department: 'BIO',
      thresholds: { delayed_evaluation_days: 3, inactivity_threshold_days: 7 },
      review_queue_ageing: {
        buckets: [
          { label: '0-2 days', count: 0 },
          { label: '3-7 days', count: 0 },
          { label: '8+ days', count: 0 },
        ],
        total_pending: 0,
        delayed_evaluations_count: 0,
      },
      teams_at_risk: { total_at_risk: 0, items: [] },
      workspace_evaluation_progress: [],
      submission_statistics: {
        total_submissions: 0,
        pending_review: 0,
        in_review: 0,
        evaluated: 0,
        published: 0,
        publication_rate_pct: 0.0,
      },
      needs_attention: [],
    });

    render(<DepartmentHealthSection onNavigate={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText(/No urgent departmental bottlenecks detected/i)).toBeInTheDocument();
    });
    expect(screen.getByText(/No teams flagged for missed deadlines or inactivity/i)).toBeInTheDocument();
    expect(screen.getByText(/No workspaces configured in this department yet/i)).toBeInTheDocument();
  });

  it('renders error alert and recovers on Retry', async () => {
    adminApi.getDepartmentHealth
      .mockRejectedValueOnce(new Error('Network error'))
      .mockResolvedValueOnce(sampleHealth);

    render(<DepartmentHealthSection onNavigate={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Network error');
    });

    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));

    await waitFor(() => {
      expect(screen.getByText('3 delayed evaluation(s)')).toBeInTheDocument();
    });
  });
});
