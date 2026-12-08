/**
 * Submission API Service
 * 
 * Provides HTTP client integration for review milestone submissions:
 * draft saving, commit SHA binding, external resource linking, and final submission.
 */

import { apiRequest } from './client';

export const submissionApi = {
  getSubmissions: (projectId, options = {}) => apiRequest(`/projects/${projectId}/submissions`, options),
  createSubmission: (
    projectId,
    roundId,
    {
      notes = null,
      link = null,
      githubCommitSha = null,
      changelog = null,
      readinessChecklist = null,
      isDraft = false,
    }
  ) =>
    apiRequest(`/projects/${projectId}/rounds/${roundId}/submissions`, {
      method: 'POST',
      body: {
        notes,
        link,
        github_commit_sha: githubCommitSha,
        ...(changelog ? { changelog } : {}),
        ...(readinessChecklist ? { readiness_checklist: readinessChecklist } : {}),
        is_draft: isDraft,
      },
    }),
  updateDraft: (
    submissionId,
    { notes = null, link = null, githubCommitSha = null, changelog = null, readinessChecklist = null }
  ) =>
    apiRequest(`/submissions/${submissionId}/draft`, {
      method: 'PATCH',
      body: {
        notes,
        link,
        github_commit_sha: githubCommitSha,
        ...(changelog !== null ? { changelog } : {}),
        ...(readinessChecklist ? { readiness_checklist: readinessChecklist } : {}),
      },
    }),
  finalizeSubmit: (submissionId) =>
    apiRequest(`/submissions/${submissionId}/submit`, {
      method: 'POST',
    }),
  compareSubmission: (submissionId, { baseVersionNumber = null, targetVersionNumber = null } = {}) => {
    const params = new URLSearchParams();
    if (baseVersionNumber) params.set('base_version_number', String(baseVersionNumber));
    if (targetVersionNumber) params.set('target_version_number', String(targetVersionNumber));
    const qs = params.toString();
    return apiRequest(`/submissions/${submissionId}/compare${qs ? `?${qs}` : ''}`);
  },
};
