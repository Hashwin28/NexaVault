/**
 * Workspace API Service
 * 
 * Provides HTTP client integration for academic workspaces:
 * creation, archiving, co-staff assignment, notices management, and review rounds.
 */

import { apiRequest, appendPaginationParams, unwrapItems } from './client';

export const workspaceApi = {
  getMyWorkspaces: (pagination = {}) => {
    const qs = appendPaginationParams(new URLSearchParams(), pagination).toString();
    return apiRequest(`/workspaces/${qs ? `?${qs}` : ''}`).then(unwrapItems);
  },
  getWorkspace: (id) => apiRequest(`/workspaces/${id}`),
  createWorkspace: (data) => apiRequest('/workspaces/', { method: 'POST', body: data }),
  archiveWorkspace: (id) => apiRequest(`/workspaces/${id}/archive`, { method: 'PATCH' }),
  
  // Co-Staff management
  addCoStaff: (id, email) => apiRequest(`/workspaces/${id}/staff`, { method: 'POST', body: { staff_email: email } }),
  removeCoStaff: (id, staffId) => apiRequest(`/workspaces/${id}/staff/${staffId}`, { method: 'DELETE' }),
  
  // Access Requests
  getStaffRequests: (id, pagination = {}) => {
    const qs = appendPaginationParams(new URLSearchParams(), pagination).toString();
    return apiRequest(`/workspaces/${id}/staff-requests${qs ? `?${qs}` : ''}`).then(unwrapItems);
  },
  requestAccess: (id) => apiRequest(`/workspaces/${id}/request-access`, { method: 'POST' }),
  approveStaffRequest: (id, requestId) => apiRequest(`/workspaces/${id}/staff-requests/${requestId}/approve`, { method: 'POST' }),
  rejectStaffRequest: (id, requestId) => apiRequest(`/workspaces/${id}/staff-requests/${requestId}/reject`, { method: 'POST' }),

  // Notice board
  getNotices: (id, pagination = {}) => {
    const qs = appendPaginationParams(new URLSearchParams(), pagination).toString();
    return apiRequest(`/workspaces/${id}/notices${qs ? `?${qs}` : ''}`).then(unwrapItems);
  },
  createNotice: (id, data) => apiRequest(`/workspaces/${id}/notices`, { method: 'POST', body: data }),
  updateNotice: (id, noticeId, data) => apiRequest(`/workspaces/${id}/notices/${noticeId}`, { method: 'PATCH', body: data }),
  deleteNotice: (id, noticeId) => apiRequest(`/workspaces/${id}/notices/${noticeId}`, { method: 'DELETE' }),

  // Review rounds
  getRounds: (id, options = {}, pagination = {}) => {
    const qs = appendPaginationParams(new URLSearchParams(), pagination).toString();
    return apiRequest(`/workspaces/${id}/rounds${qs ? `?${qs}` : ''}`, options).then(unwrapItems);
  },
  createRound: (id, data) => apiRequest(`/workspaces/${id}/rounds`, { method: 'POST', body: data }),
  updateRound: (id, roundId, data) => apiRequest(`/workspaces/${id}/rounds/${roundId}`, { method: 'PATCH', body: data }),
  deleteRound: (id, roundId) => apiRequest(`/workspaces/${id}/rounds/${roundId}`, { method: 'DELETE' }),

  // Enrolled groups and projects inspector
  getWorkspaceGroups: (id, pagination = {}) => {
    const qs = appendPaginationParams(new URLSearchParams(), pagination).toString();
    return apiRequest(`/workspaces/${id}/groups${qs ? `?${qs}` : ''}`).then(unwrapItems);
  },
  getWorkspaceProjects: (id, pagination = {}) => {
    const qs = appendPaginationParams(new URLSearchParams(), pagination).toString();
    return apiRequest(`/workspaces/${id}/projects${qs ? `?${qs}` : ''}`).then(unwrapItems);
  },

  // Workspace Membership & Scoped Group Assignment (Stage 3)
  enrollInWorkspace: (id) => apiRequest(`/workspaces/${id}/enroll`, { method: 'POST' }),
  leaveWorkspace: (id) => apiRequest(`/workspaces/${id}/leave`, { method: 'POST' }),
  getWorkspaceMembers: (id, pagination = {}) => {
    const qs = appendPaginationParams(new URLSearchParams(), pagination).toString();
    return apiRequest(`/workspaces/${id}/members${qs ? `?${qs}` : ''}`).then(unwrapItems);
  },
  addWorkspaceMember: (id, data) => apiRequest(`/workspaces/${id}/members`, { method: 'POST', body: data }),
  updateWorkspaceMemberStatus: (id, userId, status) =>
    apiRequest(`/workspaces/${id}/members/${userId}`, { method: 'PATCH', body: { status } }),
  removeWorkspaceMember: (id, userId) =>
    apiRequest(`/workspaces/${id}/members/${userId}`, { method: 'DELETE' }),
  assignGroupMember: (id, groupId, userId) =>
    apiRequest(`/workspaces/${id}/groups/${groupId}/assign`, { method: 'POST', body: { user_id: userId } }),

  // Dashboard visibility feeds (Student + Staff)
  getDashboardDeadlines: (limit = 5) => apiRequest(`/workspaces/dashboard/deadlines?limit=${limit}`),
  getDashboardNotices: (limit = 5) => apiRequest(`/workspaces/dashboard/notices?limit=${limit}`),
};
