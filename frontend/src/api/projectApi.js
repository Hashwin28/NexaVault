/**
 * Project API Service
 * 
 * Provides HTTP client integration for project workspace lifecycle:
 * project creation, status updates, collaborative comments, and GitHub repository sync.
 */

import { apiRequest } from './client';

export const projectApi = {
  createProject: (workspaceId, name, description = null) =>
    apiRequest('/projects/', {
      method: 'POST',
      body: { workspace_id: workspaceId, name, ...(description ? { description } : {}) },
    }),
  getProject: (id, options = {}) => apiRequest(`/projects/${id}`, options),
  getStaffProjects: (workspaceId = null, options = {}) =>
    apiRequest(`/projects/staff/oversight${workspaceId ? `?workspace_id=${encodeURIComponent(workspaceId)}` : ''}`, options),
  getStaffProjectOversight: (projectId, options = {}) =>
    apiRequest(`/projects/${projectId}/oversight`, options),
  getUpdates: (projectId, options = {}) => apiRequest(`/projects/${projectId}/updates`, options),
  getThread: (projectId, { limit = 20, offset = 0 } = {}, options = {}) =>
    apiRequest(`/projects/${projectId}/thread?limit=${limit}&offset=${offset}`, options),
  updateMilestoneStatus: (projectId, milestoneStatus, note = null) =>
    apiRequest(`/projects/${projectId}/milestone-status`, {
      method: 'PATCH',
      body: {
        milestone_status: milestoneStatus,
        ...(note ? { note } : {}),
      },
    }),
  postUpdate: (projectId, contentOrObj, link = null) => {
    let body = {};
    if (typeof contentOrObj === 'object' && contentOrObj !== null) {
      body = {
        content: contentOrObj.content,
        ...(contentOrObj.link ? { link: contentOrObj.link } : {}),
      };
    } else {
      body = {
        content: contentOrObj,
        ...(link ? { link } : {}),
      };
    }
    return apiRequest(`/projects/${projectId}/updates`, {
      method: 'POST',
      body,
    });
  },
  postComment: (projectId, updateId, contentOrObj) => {
    const content = (typeof contentOrObj === 'object' && contentOrObj !== null)
      ? contentOrObj.content
      : contentOrObj;
    return apiRequest(`/projects/${projectId}/updates/${updateId}/comments`, {
      method: 'POST',
      body: { content },
    });
  },
  getGithub: (projectId, options = {}) => apiRequest(`/projects/${projectId}/github`, options),
  linkGithub: (projectId, repoUrl) =>
    apiRequest(`/projects/${projectId}/github`, {
      method: 'POST',
      body: { repo_url: repoUrl },
    }),
  syncGithub: (projectId) =>
    apiRequest(`/projects/${projectId}/github/sync`, {
      method: 'POST',
    }),
  unlinkGithub: (projectId) =>
    apiRequest(`/projects/${projectId}/github`, {
      method: 'DELETE',
    }),
  getGithubAnalytics: (projectId, options = {}) =>
    apiRequest(`/projects/${projectId}/github/analytics`, options),
  refreshGithubAnalytics: (projectId, { full = false } = {}) =>
    apiRequest(`/projects/${projectId}/github/analytics/refresh${full ? '?full=true' : ''}`, {
      method: 'POST',
    }),
  associateGithubRepository: (projectId, repoUrl) =>
    apiRequest(`/projects/${projectId}/github/repository`, {
      method: 'PUT',
      body: { repo_url: repoUrl },
    }),
  mapGithubContributor: (projectId, { user_id, github_username, github_user_id = null }) =>
    apiRequest(`/projects/${projectId}/github/contributors/map`, {
      method: 'PUT',
      body: {
        user_id,
        github_username,
        ...(github_user_id ? { github_user_id } : {}),
      },
    }),
  unmapGithubContributor: (projectId, userId) =>
    apiRequest(`/projects/${projectId}/github/contributors/map/${userId}`, {
      method: 'DELETE',
    }),
  getProgress: (projectId, options = {}) => apiRequest(`/projects/${projectId}/progress`, options),
  updateProgress: (projectId, data) =>
    apiRequest(`/projects/${projectId}/progress`, {
      method: 'PATCH',
      body: data,
    }),
  getReviews: (projectId, options = {}) => apiRequest(`/projects/${projectId}/reviews`, options),
};
