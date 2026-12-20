import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { GroupsView } from '../GroupsView';
import { groupApi } from '../../../api/groupApi';
import { workspaceApi } from '../../../api/workspaceApi';
import * as AuthContext from '../../../context/AuthContext';

vi.mock('../../../components/common/GroupAnnouncementsPanel', () => ({
  GroupAnnouncementsPanel: ({ groupId, groupName }) => (
    <div data-testid="group-announcements">{`Announcements:${groupId}:${groupName}`}</div>
  ),
}));

describe('GroupsView (Stage 3 Workspace-Scoped Groups)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    vi.spyOn(AuthContext, 'useAuth').mockReturnValue({
      user: { id: 1, full_name: 'Aarav Student', email: 's1@nexavault.edu', role: 'student' },
    });
  });

  it('switches workspace context and displays each workspace group independently', async () => {
    vi.spyOn(workspaceApi, 'getMyWorkspaces').mockResolvedValue([
      { id: 'WS-1', name: 'Distributed Systems', term: 'Fall 2026', is_open: true },
      { id: 'WS-2', name: 'Applied ML', term: 'Fall 2026', is_open: true },
    ]);
    vi.spyOn(groupApi, 'getMyGroups').mockResolvedValue([
      {
        id: 10,
        workspace_id: 'WS-1',
        workspace_name: 'Distributed Systems',
        name: 'Team Kestrel',
        code: 'KES001',
        created_at: '2026-10-01T00:00:00Z',
        member_count: 2,
        members: [
          { id: 1, full_name: 'Aarav Student', email: 's1@nexavault.edu', joined_at: '2026-10-01T00:00:00Z' },
          { id: 2, full_name: 'Diya Peer', email: 's2@nexavault.edu', joined_at: '2026-10-01T00:00:00Z' },
        ],
      },
      {
        id: 20,
        workspace_id: 'WS-2',
        workspace_name: 'Applied ML',
        name: 'Team Tensor',
        code: 'TEN002',
        created_at: '2026-10-02T00:00:00Z',
        member_count: 2,
        members: [
          { id: 1, full_name: 'Aarav Student', email: 's1@nexavault.edu', joined_at: '2026-10-02T00:00:00Z' },
          { id: 3, full_name: 'Rohan Peer', email: 's3@nexavault.edu', joined_at: '2026-10-02T00:00:00Z' },
        ],
      },
    ]);

    render(<GroupsView onNavigate={vi.fn()} />);

    await waitFor(() => {
      expect(screen.getByText('Team Kestrel')).toBeTruthy();
    });
    expect(screen.getByText('KES001')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: /WS-2/i }));

    await waitFor(() => {
      expect(screen.getByText('Team Tensor')).toBeTruthy();
    });
    expect(screen.getByText('TEN002')).toBeTruthy();
  });
});
