import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { StaffProjectsView } from '../../../pages/Staff/StaffProjectsView';
import { projectApi } from '../../../api/projectApi';
import { workspaceApi } from '../../../api/workspaceApi';

vi.mock('../../../api/projectApi', () => ({
  projectApi: {
    getStaffProjects: vi.fn(),
    updateResearchFlag: vi.fn(),
  },
}));

vi.mock('../../../api/workspaceApi', () => ({
  workspaceApi: {
    getMyWorkspaces: vi.fn(),
  },
}));

const SAMPLE_PROJECTS = [
  {
    project_id: 1,
    name: 'ML Compiler',
    description: 'Optimizing IR passes',
    created_at: '2026-10-01T10:00:00Z',
    progress_percentage: 80,
    github_repo_url: null,
    workspace_id: 'CS401',
    workspace_name: 'Capstone',
    group_id: 10,
    group_name: 'Alpha',
    group_code: 'ALP1',
    members: [],
    submission_count: 1,
    grading_status: 'APPROVED',
    results_status: 'PUBLISHED',
    research_flag: 'CONFERENCE_PAPER',
  },
  {
    project_id: 2,
    name: 'Quantum Router',
    description: 'Entanglement routing',
    created_at: '2026-10-02T10:00:00Z',
    progress_percentage: 60,
    github_repo_url: null,
    workspace_id: 'CS401',
    workspace_name: 'Capstone',
    group_id: 11,
    group_name: 'Beta',
    group_code: 'BET1',
    members: [],
    submission_count: 0,
    grading_status: 'PENDING',
    results_status: 'PENDING',
    research_flag: null,
  },
];

describe('StaffProjectsView research flag workflow', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    workspaceApi.getMyWorkspaces.mockResolvedValue([{ id: 'CS401', name: 'Capstone' }]);
    projectApi.getStaffProjects.mockResolvedValue(SAMPLE_PROJECTS);
  });

  it('filters projects by research flag and allows inline flagging', async () => {
    projectApi.updateResearchFlag.mockResolvedValue({
      id: 2,
      research_flag: 'PATENT',
      research_flagged_at: '2026-12-10T12:00:00Z',
      research_flagged_by_name: 'Dr. Faculty',
    });

    render(<StaffProjectsView onSelectProject={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText('ML Compiler')).toBeInTheDocument();
      expect(screen.getByText('Quantum Router')).toBeInTheDocument();
    });

    // Filter to Conference Paper
    const filterSelect = screen.getByLabelText('Filter by research flag');
    fireEvent.change(filterSelect, { target: { value: 'CONFERENCE_PAPER' } });
    expect(screen.getByText('ML Compiler')).toBeInTheDocument();
    expect(screen.queryByText('Quantum Router')).not.toBeInTheDocument();

    // Filter to Unflagged
    fireEvent.change(filterSelect, { target: { value: 'UNFLAGGED' } });
    expect(screen.queryByText('ML Compiler')).not.toBeInTheDocument();
    expect(screen.getByText('Quantum Router')).toBeInTheDocument();

    // Flag Quantum Router as Patent
    const inlineSelect = screen.getByLabelText('Research flag for Quantum Router');
    fireEvent.change(inlineSelect, { target: { value: 'PATENT' } });

    await waitFor(() => {
      expect(projectApi.updateResearchFlag).toHaveBeenCalledWith(2, 'PATENT');
    });

    // Switch filter to PATENT and verify Quantum Router appears
    fireEvent.change(filterSelect, { target: { value: 'PATENT' } });
    expect(screen.getByText('Quantum Router')).toBeInTheDocument();
  });
});
