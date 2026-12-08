import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { ProjectFeedbackThread } from '../ProjectFeedbackThread';
import { projectApi } from '../../../api/projectApi';

describe('ProjectFeedbackThread', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('renders chronological updates, replies, status events, and supports load earlier', async () => {
    const getThreadSpy = vi
      .spyOn(projectApi, 'getThread')
      .mockResolvedValueOnce({
        project_id: 1,
        milestone_status: 'IN_PROGRESS',
        total: 3,
        limit: 15,
        offset: 0,
        has_more: true,
        items: [
          {
            id: 2,
            project_id: 1,
            author_id: 10,
            author_name: 'Alice',
            author_role: 'student',
            content: 'Uploaded prototype <script>alert(1)</script>',
            link: 'https://github.com/example/repo',
            entry_type: 'UPDATE',
            created_at: '2026-12-08T10:00:00Z',
            comments: [
              {
                id: 11,
                update_id: 2,
                author_id: 20,
                author_name: 'Prof. Bob',
                author_role: 'staff',
                content: 'Add unit tests next.',
                created_at: '2026-12-08T10:15:00Z',
              },
            ],
          },
          {
            id: 3,
            project_id: 1,
            author_id: 10,
            author_name: 'Alice',
            author_role: 'student',
            content: 'Status changed from Blocked to In Progress',
            entry_type: 'STATUS_CHANGE',
            status_from: 'BLOCKED',
            status_to: 'IN_PROGRESS',
            created_at: '2026-12-08T11:00:00Z',
            comments: [],
          },
        ],
      })
      .mockResolvedValueOnce({
        project_id: 1,
        milestone_status: 'IN_PROGRESS',
        total: 3,
        limit: 15,
        offset: 2,
        has_more: false,
        items: [
          {
            id: 1,
            project_id: 1,
            author_id: 10,
            author_name: 'Alice',
            author_role: 'student',
            content: 'Initial kickoff note',
            entry_type: 'UPDATE',
            created_at: '2026-12-08T09:00:00Z',
            comments: [],
          },
        ],
      });

    render(<ProjectFeedbackThread projectId={1} initialMilestoneStatus="IN_PROGRESS" />);

    await waitFor(() => {
      expect(screen.getByText(/Uploaded prototype/)).toBeInTheDocument();
    });

    // Safe text rendering (no <script> tag injected into DOM)
    expect(document.querySelector('script')).toBeNull();
    expect(screen.getByText('Add unit tests next.')).toBeInTheDocument();
    expect(screen.getByText('Staff')).toBeInTheDocument();

    // Load earlier messages
    fireEvent.click(screen.getByRole('button', { name: /Load earlier messages/i }));
    await waitFor(() => {
      expect(screen.getByText('Initial kickoff note')).toBeInTheDocument();
    });
    expect(getThreadSpy).toHaveBeenCalledTimes(2);
  });

  it('allows posting update, inline reply, and changing milestone status', async () => {
    vi.spyOn(projectApi, 'getThread').mockResolvedValue({
      project_id: 1,
      milestone_status: 'IN_PROGRESS',
      total: 0,
      has_more: false,
      items: [],
    });

    vi.spyOn(projectApi, 'postUpdate').mockResolvedValue({
      id: 50,
      project_id: 1,
      author_id: 10,
      author_name: 'Alice',
      author_role: 'student',
      content: 'Ready for check',
      entry_type: 'UPDATE',
      created_at: '2026-12-08T12:00:00Z',
      comments: [],
    });

    vi.spyOn(projectApi, 'postComment').mockResolvedValue({
      id: 60,
      update_id: 50,
      author_id: 20,
      author_name: 'Prof. Bob',
      author_role: 'staff',
      content: 'Reviewing tonight',
      created_at: '2026-12-08T12:05:00Z',
    });

    vi.spyOn(projectApi, 'updateMilestoneStatus').mockResolvedValue({
      project_id: 1,
      milestone_status: 'READY_FOR_REVIEW',
      event: {
        id: 51,
        project_id: 1,
        author_id: 10,
        author_name: 'Alice',
        author_role: 'student',
        content: 'Status changed from In Progress to Ready for Review',
        entry_type: 'STATUS_CHANGE',
        status_from: 'IN_PROGRESS',
        status_to: 'READY_FOR_REVIEW',
        created_at: '2026-12-08T12:06:00Z',
        comments: [],
      },
    });

    const onStatusChanged = vi.fn();
    render(<ProjectFeedbackThread projectId={1} onStatusChanged={onStatusChanged} />);

    await waitFor(() => {
      expect(screen.getByText(/No updates or mentor feedback yet/i)).toBeInTheDocument();
    });

    // Post update
    fireEvent.change(screen.getByLabelText(/Post Project Update or Feedback/i), {
      target: { value: 'Ready for check' },
    });
    fireEvent.click(screen.getByRole('button', { name: /Post Message/i }));

    await waitFor(() => {
      expect(screen.getByText('Ready for check')).toBeInTheDocument();
    });

    // Post inline reply
    fireEvent.change(screen.getByPlaceholderText('Write a reply...'), {
      target: { value: 'Reviewing tonight' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Reply' }));

    await waitFor(() => {
      expect(screen.getByText('Reviewing tonight')).toBeInTheDocument();
    });

    // Change milestone status
    fireEvent.click(screen.getByRole('button', { name: 'Ready for Review' }));
    await waitFor(() => {
      expect(onStatusChanged).toHaveBeenCalledWith('READY_FOR_REVIEW');
      expect(screen.getByText(/Status changed from In Progress to Ready for Review/i)).toBeInTheDocument();
    });
  });

  it('handles load error with Retry button', async () => {
    const spy = vi
      .spyOn(projectApi, 'getThread')
      .mockRejectedValueOnce(new Error('Thread unavailable'))
      .mockResolvedValueOnce({
        project_id: 1,
        milestone_status: 'IN_PROGRESS',
        total: 0,
        has_more: false,
        items: [],
      });

    render(<ProjectFeedbackThread projectId={1} />);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Thread unavailable');
    });

    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));

    await waitFor(() => {
      expect(screen.getByText(/No updates or mentor feedback yet/i)).toBeInTheDocument();
    });
    expect(spy).toHaveBeenCalledTimes(2);
  });
});
