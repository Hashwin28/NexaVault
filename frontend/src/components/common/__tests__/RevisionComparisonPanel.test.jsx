import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import { RevisionComparisonPanel } from '../RevisionComparisonPanel';
import { submissionApi } from '../../../api/submissionApi';

describe('RevisionComparisonPanel', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('renders status trail, highlighted changes, collapsed unchanged fields, and missing fields', async () => {
    vi.spyOn(submissionApi, 'compareSubmission').mockResolvedValue({
      submission_id: 10,
      project_id: 1,
      round_id: 2,
      round_title: 'Round 1',
      has_previous: true,
      available_versions: [1, 2],
      base_version: { version_number: 1, status: 'REVISION_REQUESTED' },
      target_version: { version_number: 2, status: 'SUBMITTED' },
      status_trail: ['Submitted (v1)', 'Revision Requested', 'Resubmitted (v2)'],
      diffs: [
        {
          field: 'notes',
          label: 'Submission Notes',
          previous: 'Old notes',
          current: 'Updated notes with tests',
          changed: true,
          missing: false,
        },
        {
          field: 'link',
          label: 'Deliverable Link',
          previous: 'https://example.com/v1',
          current: 'https://example.com/v1',
          changed: false,
          missing: false,
        },
        {
          field: 'github_commit_sha',
          label: 'Commit Reference',
          previous: null,
          current: null,
          changed: false,
          missing: true,
        },
        {
          field: 'changelog',
          label: 'Student Changelog',
          previous: null,
          current: 'Added unit tests',
          changed: true,
          missing: false,
        },
      ],
    });

    render(<RevisionComparisonPanel submissionId={10} />);

    await waitFor(() => {
      expect(screen.getByText('Comparing v1 vs v2')).toBeInTheDocument();
    });

    expect(screen.getByTestId('revision-status-trail')).toHaveTextContent('Revision Requested');
    expect(screen.getByText('Updated notes with tests')).toBeInTheDocument();
    expect(screen.getByText('Added unit tests')).toBeInTheDocument();

    // Unchanged fields hidden by default until toggled
    expect(screen.queryByTestId('diff-row-link')).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: /Show unchanged fields \(2\)/i }));
    expect(screen.getByTestId('diff-row-link')).toBeInTheDocument();
    expect(screen.getByText(/Not provided in either version/i)).toBeInTheDocument();
  });

  it('renders first-submission state when no previous version exists', async () => {
    vi.spyOn(submissionApi, 'compareSubmission').mockResolvedValue({
      submission_id: 11,
      has_previous: false,
      available_versions: [1],
      diffs: [],
      status_trail: ['Submitted (v1)'],
    });

    render(<RevisionComparisonPanel submissionId={11} />);

    await waitFor(() => {
      expect(screen.getByText(/First submission — no previous version to compare/i)).toBeInTheDocument();
    });
  });

  it('handles API errors with Retry', async () => {
    const spy = vi
      .spyOn(submissionApi, 'compareSubmission')
      .mockRejectedValueOnce(new Error('Compare failed'))
      .mockResolvedValueOnce({
        submission_id: 12,
        has_previous: false,
        available_versions: [1],
        diffs: [],
        status_trail: ['Submitted (v1)'],
      });

    render(<RevisionComparisonPanel submissionId={12} />);

    await waitFor(() => {
      expect(screen.getByRole('alert')).toHaveTextContent('Compare failed');
    });

    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));

    await waitFor(() => {
      expect(screen.getByText(/First submission/i)).toBeInTheDocument();
    });
    expect(spy).toHaveBeenCalledTimes(2);
  });
});
