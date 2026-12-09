import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { ResultsView } from '../ResultsView';
import { resultApi } from '../../../api/resultApi';

describe('ResultsView (Workspace-Specific Weighted Results)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('renders workspace-by-workspace weighted totals, published rounds, and neutral unpublished rounds', async () => {
    vi.spyOn(resultApi, 'getMyResults').mockResolvedValue({
      total_earned: 40,
      total_possible: 50,
      cumulative_percentage: 80,
      results: [],
      workspaces: [
        {
          workspace_id: 'WS-1',
          workspace_name: 'Distributed Systems',
          workspace_term: 'Fall 2026',
          project_name: 'Raft KV',
          weighted_earned: 32,
          weighted_published_max: 40,
          weighted_total_configured: 100,
          percentage: 80,
          has_pending_rounds: true,
          total_label: 'Partial Total (Published Rounds Only)',
          published_rounds_count: 1,
          total_rounds_count: 2,
          rounds: [
            {
              round_id: 1,
              round_title: 'Architecture Review',
              round_order: 1,
              max_score: 50,
              weight: 40,
              criteria: 'System invariants and design',
              publication_status: 'PUBLISHED',
              score: 40,
              percentage: 80,
              weighted_contribution: 32,
              feedback: 'Strong fault tolerance analysis',
              reviewer_name: 'Prof. Ada',
              released_at: '2026-12-01T10:00:00Z',
              history: [
                {
                  event_type: 'PUBLISHED',
                  new_score: 40,
                  timestamp: '2026-12-01T10:00:00Z',
                },
              ],
            },
            {
              round_id: 2,
              round_title: 'Final Demo',
              round_order: 2,
              max_score: 100,
              weight: 60,
              criteria: 'Live cluster demo',
              publication_status: 'NOT_YET_PUBLISHED',
              score: null,
              feedback: null,
              history: [],
            },
          ],
          results: [],
        },
        {
          workspace_id: 'WS-2',
          workspace_name: 'Machine Learning',
          workspace_term: 'Fall 2026',
          weighted_earned: 0,
          weighted_published_max: 0,
          weighted_total_configured: 100,
          percentage: 0,
          has_pending_rounds: true,
          total_label: 'Pending Publication',
          published_rounds_count: 0,
          total_rounds_count: 1,
          rounds: [],
          results: [],
        },
      ],
    });

    render(<ResultsView />);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Distributed Systems' })).toBeInTheDocument();
    });

    expect(screen.getByText('Partial Total (Published Rounds Only)')).toBeInTheDocument();
    expect(screen.getByText('Strong fault tolerance analysis')).toBeInTheDocument();
    expect(screen.getByText(/Weighted: \+32\.00 \/ 40%/i)).toBeInTheDocument();
    expect(screen.getByText(/System invariants and design/i)).toBeInTheDocument();
    expect(screen.getAllByText('Not yet published').length).toBeGreaterThanOrEqual(1);

    // Workspace tab filter
    fireEvent.click(screen.getByRole('tab', { name: 'Machine Learning' }));
    expect(screen.queryByRole('heading', { name: 'Distributed Systems' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Machine Learning' })).toBeInTheDocument();
  });

  it('handles API failure with Retry button', async () => {
    const spy = vi
      .spyOn(resultApi, 'getMyResults')
      .mockRejectedValueOnce(new Error('Results service offline'))
      .mockResolvedValueOnce({ total_earned: 0, total_possible: 0, cumulative_percentage: 0, results: [], workspaces: [] });

    render(<ResultsView />);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Results service offline');
    });

    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));

    await waitFor(() => {
      expect(screen.getByText(/No Workspaces or Results Found/i)).toBeInTheDocument();
    });
    expect(spy).toHaveBeenCalledTimes(2);
  });
});
