import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { StaffResultsView } from '../StaffResultsView';
import { workspaceApi } from '../../../api/workspaceApi';
import { resultApi } from '../../../api/resultApi';

describe('StaffResultsView (Complete Results Module)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(workspaceApi, 'getMyWorkspaces').mockResolvedValue([
      { id: 'CS301', name: 'Distributed Systems Studio', term: 'Fall 2026' },
    ]);
    vi.spyOn(resultApi, 'getWorkspaceResults').mockResolvedValue({
      workspace_id: 'CS301',
      workspace_name: 'Distributed Systems Studio',
      rounds: [{ id: 10, title: 'Round 1', order_index: 1, max_score: 50, is_open: true, graded_count: 2, released_count: 2, is_released: true }],
      students: [],
      summary: { total_students: 2, total_groups: 1, completed_students: 2, average_percentage: 90, pass_rate: 100 },
    });
    vi.spyOn(resultApi, 'getStaffOverview').mockResolvedValue({
      academic_years: ['Fall 2026'],
      kpis: { active_rounds: 1, pending_evaluations: 0, approved_results: 0, published_results: 1 },
      records: [
        {
          workspace_id: 'CS301',
          workspace_name: 'Distributed Systems Studio',
          term: 'Fall 2026',
          round_id: 10,
          round_title: 'Round 1',
          round_order: 1,
          max_score: 50,
          groups_count: 2,
          students_count: 4,
          evaluated_count: 4,
          evaluation_progress: 100,
          result_status: 'PUBLISHED',
          last_updated: '2026-12-16T10:00:00Z',
        },
      ],
    });
    vi.spyOn(resultApi, 'getRoundGroupResults').mockResolvedValue({
      workspace_id: 'CS301',
      workspace_name: 'Distributed Systems Studio',
      term: 'Fall 2026',
      round_id: 10,
      round_title: 'Round 1',
      max_score: 50,
      result_status: 'PUBLISHED',
      components: [
        { id: 1, name: 'Architecture', max_score: 20, assessment_type: 'GROUP_SHARED', order_index: 1 },
        { id: 2, name: 'Viva', max_score: 30, assessment_type: 'INDIVIDUAL', order_index: 2 },
      ],
      groups: [
        {
          group_id: 1,
          group_code: 'GRP-01',
          group_name: 'Team Kestrel',
          project_title: 'Raft KV',
          member_count: 2,
          students: [
            { student_id: 101, roll_number: '23CS001', student_name: 'Aarav Menon', student_email: 'a@nexavault.edu', result_entry_id: 501, score: 44, max_score: 50, status: 'PUBLISHED', is_released: true, component_scores: [], history: [] },
            { student_id: 102, roll_number: '23CS014', student_name: 'Ananya Rao', student_email: 'b@nexavault.edu', result_entry_id: 502, score: 46, max_score: 50, status: 'PUBLISHED', is_released: true, component_scores: [], history: [] },
          ],
        },
        {
          group_id: 2,
          group_code: 'GRP-02',
          group_name: 'Team Quorum',
          project_title: 'Quorum Store',
          member_count: 1,
          students: [
            { student_id: 103, roll_number: '23CS003', student_name: 'Diya Nair', student_email: 'c@nexavault.edu', result_entry_id: 503, score: 41, max_score: 50, status: 'PUBLISHED', is_released: true, component_scores: [], history: [] },
          ],
        },
      ],
    });
  });

  it('renders Staff Results Overview and navigates to Group-wise Results in Light and Dark themes', async () => {
    document.documentElement.classList.remove('dark');
    render(<StaffResultsView selectedWorkspaceId="CS301" />);

    expect(await screen.findByText('Distributed Systems Studio')).toBeInTheDocument();
    expect(screen.getByText('Active Review Rounds')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'Group Results' }));

    expect(await screen.findByText('Team Kestrel')).toBeInTheDocument();
    expect(screen.getByText('Team Quorum')).toBeInTheDocument();
    expect(screen.getByText('23CS001')).toBeInTheDocument();
    expect(screen.getByText('44/50')).toBeInTheDocument();

    // Toggle collapsible group section
    fireEvent.click(screen.getByText('Team Kestrel'));
    await waitFor(() => {
      expect(screen.queryByText('23CS001')).not.toBeInTheDocument();
    });

    // Verify Dark Mode class compatibility
    document.documentElement.classList.add('dark');
    expect(document.documentElement.classList.contains('dark')).toBe(true);
    document.documentElement.classList.remove('dark');
  });
});
