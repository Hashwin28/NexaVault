import React from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import GitHubContributionAnalytics from '../GitHubContributionAnalytics';
import CommitDistributionChart from '../CommitDistributionChart';
import { StaffProjectDetailView } from '../../../pages/Staff/StaffProjectDetailView';
import { projectApi } from '../../../api/projectApi';

const SAMPLE_ANALYTICS = {
  project_id: 42,
  project_name: 'Distributed KV Store',
  workspace_id: 'CS204-DSA',
  has_repository: true,
  repository: {
    id: 7,
    repo_url: 'https://github.com/team-alpha/kv-store',
    owner: 'team-alpha',
    name: 'kv-store',
    full_name: 'team-alpha/kv-store',
    github_repo_id: 987654,
    default_branch: 'main',
    is_private: false,
  },
  sync_status: 'SYNCED',
  sync_error: null,
  sync_error_code: null,
  last_synced_at: '2026-12-04T08:00:00Z',
  last_sync_attempt_at: '2026-12-04T08:00:00Z',
  last_synced_commit_sha: 'abc1234',
  total_commits: 45,
  total_contributors: 3,
  identified_contributors_count: 2,
  unmapped_contributors_count: 1,
  contributors: [
    {
      contributor_key: 'gh_id:101',
      display_name: 'Alice Johnson',
      github_login: 'alice-gh',
      github_user_id: 101,
      author_name: 'Alice Johnson',
      author_email: 'alice@nexavault.edu',
      avatar_url: null,
      commit_count: 25,
      percentage: 55.56,
      is_mapped: true,
      mapping_source: 'user_profile',
      member: {
        user_id: 10,
        full_name: 'Alice Johnson',
        email: 'alice@nexavault.edu',
        roll_number: '23AID001',
        github_username: 'alice-gh',
      },
    },
    {
      contributor_key: 'gh_id:102',
      display_name: 'Bob Smith',
      github_login: 'bob-dev',
      github_user_id: 102,
      author_name: 'Bob',
      author_email: 'bob@nexavault.edu',
      avatar_url: null,
      commit_count: 14,
      percentage: 31.11,
      is_mapped: true,
      mapping_source: 'project_mapping',
      member: {
        user_id: 11,
        full_name: 'Bob Smith',
        email: 'bob@nexavault.edu',
        roll_number: '23AID002',
        github_username: 'bob-dev',
      },
    },
    {
      contributor_key: 'gh_id:999',
      display_name: '@ext-helper',
      github_login: 'ext-helper',
      github_user_id: 999,
      author_name: 'External Helper',
      author_email: 'ext@example.com',
      avatar_url: null,
      commit_count: 6,
      percentage: 13.33,
      is_mapped: false,
      mapping_source: null,
      member: null,
    },
  ],
  team_members: [
    {
      user_id: 10,
      full_name: 'Alice Johnson',
      email: 'alice@nexavault.edu',
      roll_number: '23AID001',
      github_username: 'alice-gh',
      github_user_id: 101,
      is_verified_mapping: true,
      mapping_source: 'user_profile',
      commit_count: 25,
    },
    {
      user_id: 11,
      full_name: 'Bob Smith',
      email: 'bob@nexavault.edu',
      roll_number: '23AID002',
      github_username: 'bob-dev',
      github_user_id: 102,
      is_verified_mapping: true,
      mapping_source: 'project_mapping',
      commit_count: 14,
    },
  ],
};

describe('CommitDistributionChart', () => {
  it('renders vertical bars with exact commit counts and contributor names', () => {
    render(<CommitDistributionChart contributors={SAMPLE_ANALYTICS.contributors} />);

    expect(screen.getByRole('img', { name: /GitHub commit distribution vertical bar chart/i })).toBeInTheDocument();
    expect(screen.getByTestId('contributor-bar-0')).toHaveTextContent('25');
    expect(screen.getByTestId('contributor-bar-0')).toHaveTextContent('Alice Johnson');
    expect(screen.getByTestId('contributor-bar-1')).toHaveTextContent('14');
    expect(screen.getByTestId('contributor-bar-1')).toHaveTextContent('Bob Smith');
    expect(screen.getByTestId('contributor-bar-2')).toHaveTextContent('6');
    expect(screen.getByTestId('contributor-bar-2')).toHaveTextContent('@ext-helper');
  });

  it('supports projects with many contributors by keeping bars and labels readable', () => {
    const many = Array.from({ length: 12 }, (_, idx) => ({
      contributor_key: `gh_id:${idx + 1}`,
      display_name: `Contributor ${idx + 1}`,
      github_login: `dev${idx + 1}`,
      commit_count: (12 - idx) * 3,
      percentage: 8.33,
      is_mapped: idx % 2 === 0,
    }));

    render(<CommitDistributionChart contributors={many} />);

    for (let i = 0; i < 12; i += 1) {
      expect(screen.getByTestId(`contributor-bar-${i}`)).toBeInTheDocument();
    }
    expect(screen.getByTestId('contributor-bar-0')).toHaveTextContent('36');
    expect(screen.getByTestId('contributor-bar-11')).toHaveTextContent('3');
  });
});

describe('GitHubContributionAnalytics UI States', () => {
  it('renders loading state', () => {
    render(<GitHubContributionAnalytics loading={true} analytics={null} />);
    expect(screen.getByTestId('analytics-loading')).toBeInTheDocument();
    expect(screen.getByText(/Loading GitHub contribution analytics/i)).toBeInTheDocument();
  });

  it('renders no repository connected state and allows connecting a repo', async () => {
    const onAssociateRepo = vi.fn().mockResolvedValue({});
    render(
      <GitHubContributionAnalytics
        loading={false}
        analytics={{
          project_id: 42,
          project_name: 'KV Store',
          workspace_id: 'CS204',
          has_repository: false,
          sync_status: 'NO_REPOSITORY',
          total_commits: 0,
          contributors: [],
          team_members: [],
        }}
        onAssociateRepo={onAssociateRepo}
      />
    );

    expect(screen.getByTestId('analytics-no-repo')).toBeInTheDocument();
    const input = screen.getByPlaceholderText(/https:\/\/github\.com\/owner\/repository/i);
    fireEvent.change(input, { target: { value: 'https://github.com/team/kv-store' } });
    fireEvent.click(screen.getByRole('button', { name: /Connect Repo/i }));

    await waitFor(() => {
      expect(onAssociateRepo).toHaveBeenCalledWith('https://github.com/team/kv-store');
    });
  });

  it('renders connected repository with zero commits empty state', () => {
    render(
      <GitHubContributionAnalytics
        loading={false}
        analytics={{
          ...SAMPLE_ANALYTICS,
          sync_status: 'EMPTY_REPO',
          total_commits: 0,
          total_contributors: 0,
          identified_contributors_count: 0,
          unmapped_contributors_count: 0,
          contributors: [],
        }}
      />
    );

    expect(screen.getByTestId('analytics-no-commits')).toBeInTheDocument();
    expect(screen.getByTestId('summary-total-commits')).toHaveTextContent('0');
  });

  it('renders loaded analytics summary, chart, and unmapped contributor distinction', () => {
    render(<GitHubContributionAnalytics loading={false} analytics={SAMPLE_ANALYTICS} />);

    expect(screen.getByText('GitHub Contribution Analytics')).toBeInTheDocument();
    expect(screen.getByTestId('summary-total-commits')).toHaveTextContent('45');
    expect(screen.getByTestId('summary-identified-contributors')).toHaveTextContent('2');
    expect(screen.getByTestId('summary-unmapped-contributors')).toHaveTextContent('1');
    expect(screen.getByTestId('commit-distribution-chart')).toBeInTheDocument();
    expect(screen.getAllByText('Verified Member').length).toBeGreaterThanOrEqual(2);
    expect(screen.getAllByText('Unmapped').length).toBeGreaterThanOrEqual(2);
  });

  it('renders rate limit, inaccessible repository, and sync failure states', () => {
    const { rerender } = render(
      <GitHubContributionAnalytics
        loading={false}
        analytics={{
          ...SAMPLE_ANALYTICS,
          sync_status: 'RATE_LIMITED',
          sync_error: 'Rate limit exceeded until 12:00 UTC',
        }}
      />
    );
    expect(screen.getByTestId('analytics-rate-limit')).toBeInTheDocument();
    expect(screen.getByText(/Rate limit exceeded until 12:00 UTC/i)).toBeInTheDocument();

    rerender(
      <GitHubContributionAnalytics
        loading={false}
        analytics={{
          ...SAMPLE_ANALYTICS,
          sync_status: 'ACCESS_DENIED',
          sync_error: 'Private repo inaccessible',
          total_commits: 0,
          contributors: [],
        }}
      />
    );
    expect(screen.getByTestId('analytics-inaccessible')).toBeInTheDocument();
    expect(screen.getByText(/Private repo inaccessible/i)).toBeInTheDocument();

    rerender(
      <GitHubContributionAnalytics
        loading={false}
        analytics={{
          ...SAMPLE_ANALYTICS,
          sync_status: 'FAILED',
          sync_error: 'Network timeout contacting GitHub',
        }}
      />
    );
    expect(screen.getByTestId('analytics-sync-failed')).toBeInTheDocument();
  });

  it('disables Refresh Analytics button while refreshing and triggers refresh callback', () => {
    const onRefresh = vi.fn();
    const { rerender } = render(
      <GitHubContributionAnalytics
        loading={false}
        refreshing={false}
        analytics={SAMPLE_ANALYTICS}
        onRefresh={onRefresh}
      />
    );

    const btn = screen.getByRole('button', { name: /Refresh Analytics/i });
    expect(btn).toBeEnabled();
    fireEvent.click(btn);
    expect(onRefresh).toHaveBeenCalledTimes(1);

    rerender(
      <GitHubContributionAnalytics
        loading={false}
        refreshing={true}
        analytics={SAMPLE_ANALYTICS}
        onRefresh={onRefresh}
      />
    );
    const loadingBtn = screen.getByRole('button', { name: /Refreshing\.\.\./i });
    expect(loadingBtn).toBeDisabled();
  });

  it('invokes onRetryLoad when Retry is clicked on endpoint load error', () => {
    const onRetryLoad = vi.fn();
    const onRefresh = vi.fn();
    render(
      <GitHubContributionAnalytics
        loading={false}
        loadError="Not Found"
        analytics={null}
        onRetryLoad={onRetryLoad}
        onRefresh={onRefresh}
      />
    );

    fireEvent.click(screen.getByRole('button', { name: /Retry/i }));
    expect(onRetryLoad).toHaveBeenCalledTimes(1);
    expect(onRefresh).not.toHaveBeenCalled();
  });
});

describe('StaffProjectDetailView GitHub Contribution Analytics Integration', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('loads project analytics on open and updates chart after clicking Refresh Analytics', async () => {
    vi.spyOn(projectApi, 'getStaffProjectOversight').mockResolvedValue({
      project: {
        id: 42,
        name: 'Distributed KV Store',
        description: 'Key-value engine',
        workspace_id: 'CS204-DSA',
        workspace_name: 'DSA',
        group_id: 5,
        group_name: 'Team Quantum',
        created_at: '2026-10-01T10:00:00Z',
        progress_percentage: 75,
        github_repo_url: 'https://github.com/team-alpha/kv-store',
        members: [
          { id: 10, full_name: 'Alice Johnson', email: 'alice@nexavault.edu' },
          { id: 11, full_name: 'Bob Smith', email: 'bob@nexavault.edu' },
        ],
      },
      submissions: [],
      results: [],
      rounds: [],
    });
    vi.spyOn(projectApi, 'getUpdates').mockResolvedValue([]);
    vi.spyOn(projectApi, 'getProgress').mockResolvedValue({
      project_id: 42,
      workspace_id: 'CS204-DSA',
      progress_percentage: 75,
      approved_marks: 75,
      total_round_marks: 100,
      calculated_progress_percentage: 75,
      is_staff_override: false,
      approved_rounds: [],
    });
    vi.spyOn(projectApi, 'getGithubAnalytics').mockResolvedValue(SAMPLE_ANALYTICS);

    const updatedAnalytics = {
      ...SAMPLE_ANALYTICS,
      total_commits: 48,
      contributors: [
        { ...SAMPLE_ANALYTICS.contributors[0], commit_count: 28 },
        SAMPLE_ANALYTICS.contributors[1],
        SAMPLE_ANALYTICS.contributors[2],
      ],
    };
    const refreshSpy = vi.spyOn(projectApi, 'refreshGithubAnalytics').mockResolvedValue({
      status: 'SYNCED',
      new_commits_added: 3,
      total_commits: 48,
      incremental: true,
      analytics: updatedAnalytics,
    });

    render(<StaffProjectDetailView projectId={42} onBack={() => {}} />);

    await waitFor(() => {
      expect(screen.getByText('GitHub Contribution Analytics')).toBeInTheDocument();
      expect(screen.getByTestId('summary-total-commits')).toHaveTextContent('45');
    });

    const refreshBtn = screen.getByRole('button', { name: /Refresh Analytics/i });
    fireEvent.click(refreshBtn);

    await waitFor(() => {
      expect(refreshSpy).toHaveBeenCalledWith(42, { full: false });
      expect(screen.getByTestId('summary-total-commits')).toHaveTextContent('48');
      expect(screen.getByText(/Analytics synchronized: 3 new commits added/i)).toBeInTheDocument();
    });
  });

  it('displays Repository History Too Large banner for INCOMPLETE_PAGINATION and shows counting rule note', () => {
    const { rerender } = render(
      <GitHubContributionAnalytics
        analytics={{
          ...SAMPLE_ANALYTICS,
          sync_status: 'FAILED',
          sync_error_code: 'INCOMPLETE_PAGINATION',
          sync_error: 'Repository commit history exceeded maximum sync page limit (100 pages).',
        }}
      />
    );
    expect(screen.getByText('Repository History Too Large')).toBeInTheDocument();

    rerender(<GitHubContributionAnalytics analytics={SAMPLE_ANALYTICS} />);
    expect(screen.getByTestId('counting-rule-note')).toHaveTextContent(/Default branch history/i);
  });
});
